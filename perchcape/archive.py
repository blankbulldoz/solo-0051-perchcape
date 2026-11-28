from . import RULESET, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError
from .identity import scoped


def identity_of(inputs):
    """Archive identity is the content fingerprint of the request inputs."""
    return fingerprint(inputs)


class Archive:
    def __init__(self, store):
        self.store = store

    def freeze(self, raw):
        value = snapshot.read(raw)
        self.store.put('snapshots', value.id, value.data)
        return {'id': value.id, **value.data}

    def input(self, key):
        raw = self.store.get('snapshots', key)
        if fingerprint(raw) != key:
            raise IntegrityError('快照内容摘要与引用不同')
        return snapshot.read(raw)

    def record(self, key, plan, pressure):
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        search = scenario.search_options(plan)
        pod_keys = [scoped(pod) for pod in base.data['pods']]
        hints, _ = scenario.historical_placements(self, base.id, pod_keys)
        # inputs only carries the request and result is request-determined: ambient
        # archive history influences search ordering but never the stored bytes, so
        # identical requests remain idempotent and replayable.
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, search=search,
                      ruleset=RULESET)
        result = rehearsal.simulate(base, waves, stress, search, hints)
        payload = dict(inputs=inputs, result=result)
        identity = identity_of(inputs)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if identity_of(payload['inputs']) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key):
        record = self.get(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        pod_keys = [scoped(pod) for pod in snapshot_used.data['pods']]
        hints, _ = scenario.historical_placements(self, inputs['snapshot'], pod_keys)
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'],
                                    inputs['search'], hints)
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def lineage(self, key):
        """Explain which proven placements were reused as hints for this request."""
        record = self.get(key)
        snapshot_id = record['inputs']['snapshot']
        pod_keys = [scoped(pod) for pod in self.input(snapshot_id).data['pods']]
        hints, sources = scenario.historical_placements(self, snapshot_id, pod_keys)
        return {'id': key, 'hints': hints, 'sources': sources}

    def probe(self, key, plan, pressure):
        """Dry-run a plan without archiving, exposing volatile search counters/timing."""
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        search = scenario.search_options(plan)
        pod_keys = [scoped(pod) for pod in base.data['pods']]
        hints, _ = scenario.historical_placements(self, base.id, pod_keys)
        return rehearsal.probe(base, waves, stress, search, hints)
