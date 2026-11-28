from . import RULESET, rehearsal, scale, scenario, snapshot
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

    def record_scale(self, snapshot_key, plan):
        base = self.input(snapshot_key)
        normalized = scale.read_plan(plan, base)
        payload = dict(snapshot=base.id, ruleset=RULESET, plan=normalized,
                       preview=scale.preview(base, normalized))
        identity = fingerprint(payload)
        self.store.put('scale_plans', identity, payload)
        return {'id': identity, **payload}

    def scale_input(self, key):
        payload = self.store.get('scale_plans', key)
        if fingerprint(payload) != key:
            raise IntegrityError('缩容方案摘要与引用不同')
        return payload

    def get_scale(self, key):
        payload = self.scale_input(key)
        return {'id': key, **payload}

    def record(self, key, plan, pressure):
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        scale_key = plan.get('scale_plan')
        scale_plan = None
        if scale_key is not None:
            stored = self.scale_input(scale_key)
            if stored['snapshot'] != base.id:
                raise IntegrityError('缩容方案绑定的快照与预演快照不同')
            if stored['ruleset'] != RULESET:
                raise IntegrityError('缩容方案使用了不同的规则版本')
            scale_plan = stored['plan']
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET,
                      scale_plan=scale_key)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress, scale_plan))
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
        bundle = dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)
        scale_key = record['inputs'].get('scale_plan')
        if scale_key is not None:
            bundle['scale_plan'] = self.get_scale(scale_key)
        return bundle

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        scale_plan = None
        if inputs.get('scale_plan') is not None:
            scale_plan = self.scale_input(inputs['scale_plan'])['plan']
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'], scale_plan)
        return {'id': key, 'matches': result == record['result'], 'result': result}
