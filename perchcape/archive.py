from . import RULESET, rehearsal, scenario, snapshot, uncertainty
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
        unknown = plan.get('uncertainty')
        if unknown is not None:
            model = uncertainty.read(unknown, base, stress)
            inputs = dict(snapshot=base.id, waves=waves, pressure=stress,
                          uncertainty=model, ruleset=RULESET)
            payload = dict(inputs=inputs,
                           result=uncertainty.analyze(base, waves, stress, model))
        else:
            inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
            payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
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
        snapshot_used = self.input(inputs['snapshot'])
        if 'uncertainty' in inputs:
            result = uncertainty.analyze(snapshot_used, inputs['waves'], inputs['pressure'],
                                         inputs['uncertainty'])
        else:
            result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
