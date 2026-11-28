from . import RULESET, preheat_plan, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import InputError, IntegrityError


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

    def plan_preheat(self, key, plan, pressure):
        base = self.input(key)
        if not base.data.get('preheat'):
            raise InputError('快照未声明 preheat 镜像预热事实，无法安排预拉')
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        payload = dict(inputs=inputs, result=preheat_plan.plan(base, waves, stress, base.data['preheat']))
        identity = fingerprint(payload)
        self.store.put('preheats', identity, payload)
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

    def get_preheat(self, key):
        payload = self.store.get('preheats', key)
        if fingerprint(payload) != key:
            raise IntegrityError('预热档案摘要与引用不同')
        return {'id': key, **payload}

    def replay_preheat(self, key):
        record = self.get_preheat(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预热使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = preheat_plan.plan(snapshot_used, inputs['waves'], inputs['pressure'],
                                   snapshot_used.data['preheat'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
