from . import RULESET, merge, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError
from .fields import obj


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

    def record_merge(self, raw):
        plan = obj(raw, '合并预演')
        sources = [(alias, self.input(key)) for alias, key in merge.read_sources(plan.get('sources'))]
        combined, report = merge.build(sources)
        base = snapshot.read(combined)
        self.store.put('snapshots', base.id, base.data)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(plan.get('pressure', {}), base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET,
                      sources=[dict(alias=alias, snapshot=snap.id) for alias, snap in sources])
        payload = dict(inputs=inputs, report=report, result=rehearsal.simulate(base, waves, stress))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, 'merged': base.id, **payload}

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
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
