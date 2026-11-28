from . import RULESET, merge, rehearsal, scenario, snapshot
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

    def preview_merge(self, base_key, left_key, right_key):
        base, left, right = (self.input(key) for key in (base_key, left_key, right_key))
        return merge.preview(base, left, right, self._plans({base.id, left.id, right.id}))

    def freeze_merge(self, base_key, left_key, right_key, resolutions):
        base, left, right = (self.input(key) for key in (base_key, left_key, right_key))
        merged, chosen = merge.build(base, left, right, resolutions)
        self.store.put('snapshots', merged.id, merged.data)
        inputs = dict(base=base.id, left=left.id, right=right.id, resolutions=chosen, ruleset=RULESET)
        payload = dict(inputs=inputs, snapshot=merged.id)
        identity = fingerprint(payload)
        self.store.put('merges', identity, payload)
        return {'id': identity, **payload}

    def merge_archive(self, key):
        payload = self.store.get('merges', key)
        if fingerprint(payload) != key:
            raise IntegrityError('合并档案摘要与引用不同')
        return {'id': key, **payload}

    def _plans(self, snapshot_ids):
        found = []
        for key in self.store.keys('rehearsals'):
            payload = self.store.get('rehearsals', key)
            inputs = payload.get('inputs', {})
            if inputs.get('snapshot') in snapshot_ids:
                found.append(dict(id=key, snapshot=inputs['snapshot'], waves=inputs['waves'],
                                  pressure=inputs['pressure'], recorded=payload.get('result')))
        return found[:merge.MAX_PLANS]
