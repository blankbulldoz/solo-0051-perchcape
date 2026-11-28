from . import RULESET, rehearsal, scenario, snapshot, takeover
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

    def prove(self, key, plan):
        base = self.input(key)
        waves = scenario.read(plan, base)
        services = takeover.selected(plan, base)
        inputs = dict(snapshot=base.id, waves=waves, services=services, ruleset=RULESET)
        payload = dict(inputs=inputs, result=takeover.prove(base, waves, services))
        identity = fingerprint(payload)
        self.store.put('proofs', identity, payload)
        return {'id': identity, **payload}

    def get(self, key, kind='rehearsals'):
        payload = self.store.get(kind, key)
        if fingerprint(payload) != key:
            raise IntegrityError('证据内容摘要与引用不同')
        return {'id': key, **payload}

    def proof(self, key):
        return self.get(key, 'proofs')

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

    def replay_proof(self, key):
        record = self.get(key, 'proofs')
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('证明使用了不同的规则版本')
        base = self.input(inputs['snapshot'])
        result = takeover.prove(base, inputs['waves'], inputs['services'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
