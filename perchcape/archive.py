from . import GENERATION_RULESET, RULESET, generation, matrix, rehearsal, scenario, snapshot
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

    def record_generation(self, key, raw):
        base = self.input(key)
        plan = matrix.read_plan(raw, base)
        inputs = dict(snapshot=base.id, **plan, ruleset=GENERATION_RULESET)
        payload = dict(inputs=inputs, result=generation.simulate(base, inputs))
        identity = fingerprint(payload)
        self.store.put('generations', identity, payload)
        return {'id': identity, **payload}

    def fetch(self, kind, key):
        payload = self.store.get(kind, key)
        if fingerprint(payload) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def get(self, key):
        return self.fetch('rehearsals', key)

    def get_generation(self, key):
        return self.fetch('generations', key)

    def bundle(self, key):
        record = self.get(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def generation_bundle(self, key):
        record = self.get_generation(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def generation_replay(self, key):
        record = self.get_generation(key)
        inputs = record['inputs']
        if inputs['ruleset'] != GENERATION_RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        result = generation.simulate(self.input(inputs['snapshot']), inputs)
        return {'id': key, 'matches': result == record['result'], 'result': result}
