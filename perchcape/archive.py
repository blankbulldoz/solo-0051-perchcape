from . import contrast as comparison
from . import rehearsal, rules, scenario, snapshot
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
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=rules.current().id)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress, rules.current()))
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
        version = inputs.get('ruleset')
        archived_rules = rules.get(version)
        if archived_rules is None or not archived_rules.executable:
            raise IntegrityError(f'规则版本 {version} 不能在线复算')
        archive_snapshot = self.input(inputs['snapshot'])
        result = rehearsal.simulate(archive_snapshot, inputs['waves'], inputs['pressure'], archived_rules)
        return {'id': key, 'ruleset': version, 'matches': result == record['result'], 'result': result}

    def contrast(self, key, snapshot_key=None, ruleset_id=None):
        return comparison.contrast(self, key, snapshot_key, ruleset_id)
