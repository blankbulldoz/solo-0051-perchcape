from . import RULESET, preparation, rehearsal, scenario, snapshot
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
        grants = preparation.read_grants(plan.get('grants', []), base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, grants=grants, ruleset=RULESET)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress, grants))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def record_preparation(self, raw):
        data = obj(raw, '准备单请求')
        base = self.input(data.get('snapshot'))
        spec = preparation.read_inputs(data, base)
        inputs = dict(spec, snapshot=base.id, ruleset=RULESET)
        payload = dict(inputs=inputs, result=preparation.plan(base, inputs))
        identity = fingerprint(payload)
        self.store.put('preparations', identity, payload)
        return {'id': identity, **payload}

    def get(self, key, kind='rehearsals'):
        payload = self.store.get(kind, key)
        if fingerprint(payload) != key:
            raise IntegrityError('档案内容摘要与引用不同')
        return {'id': key, **payload}

    def get_preparation(self, key):
        return self.get(key, 'preparations')

    def bundle(self, key, kind='rehearsals'):
        record = self.get(key, kind)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def bundle_preparation(self, key):
        return self.bundle(key, 'preparations')

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'],
                                    inputs.get('grants', []))
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def replay_preparation(self, key):
        record = self.get(key, 'preparations')
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('准备单使用了不同的规则版本')
        result = preparation.plan(self.input(inputs['snapshot']), inputs)
        return {'id': key, 'matches': result == record['result'], 'result': result}
