from . import RULESET, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError
from .journal import Journal


class Archive:
    def __init__(self, store):
        self.store = store
        self.journal = Journal(store.directory)

    def freeze(self, raw):
        value = snapshot.read(raw)
        self.journal.begin('snapshot', value.id)
        self.store.put('snapshots', value.id, value.data)
        self.journal.finish('snapshot', value.id)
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
        self.journal.begin('rehearsal', identity, detail=dict(snapshot=base.id))
        self.store.put('rehearsals', identity, payload)
        self.journal.finish('rehearsal', identity, detail=dict(snapshot=base.id))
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
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
