from . import RULESET, combined, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError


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
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def combined(self, key, plan):
        base = self.input(key)
        waves = scenario.read(plan, base)
        if plan.get('release') is None:
            # No release: keep the original no-release rehearsal verbatim so the
            # established usage stays byte-for-byte reproducible.
            return self.record(key, plan, plan.get('pressure', {}))
        gate = combined.read(plan, base, waves)
        inputs = dict(snapshot=base.id, waves=waves, release=gate['release'],
                      pressure=gate['pressure'], ruleset=RULESET)
        payload = dict(inputs=inputs, result=combined.simulate(base, gate))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if fingerprint(payload) != key:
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
        base = self.input(inputs['snapshot'])
        if 'release' in inputs:
            gate = dict(release=inputs['release'], waves=inputs['waves'], pressure=inputs['pressure'])
            result = combined.simulate(base, gate)
        else:
            result = rehearsal.simulate(base, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
