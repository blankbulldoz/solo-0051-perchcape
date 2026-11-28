from . import RULESET, observations, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import InputError, IntegrityError
from .fields import integer
from .identity import scoped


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

    def prefix(self, inputs, upto):
        """按档案当时的条件重算前 upto 波，返回 (状态, 波次记录)。

        来自父档案链的波次记录带上 inherited 标记，与存储惯例一致。
        """
        base = self.input(inputs['snapshot'])
        parent = inputs.get('parent')
        if parent is None or inputs.get('from', 1) == 1:
            state, start, rows = None, 1, []
        else:
            state, rows = self.prefix(self.get(parent)['inputs'], inputs['from'] - 1)
            rows = [row | {'inherited': True} for row in rows]
            start = inputs['from']
        state, own, _ = rehearsal.segment(base, inputs['waves'], inputs['pressure'],
                                          inputs.get('observations', ()), state, start, upto)
        return state, rows + own

    def resume(self, inputs):
        """档案自身段的起点：(状态, 继承波次)。from 为 1 时整链从新状态重算。"""
        if inputs.get('parent') is None or inputs.get('from', 1) == 1:
            return None, []
        return self.prefix(self.get(inputs['parent'])['inputs'], inputs['from'] - 1)

    def continue_(self, key, raw):
        parent = self.get(key)
        inputs = parent['inputs']
        base = self.input(inputs['snapshot'])
        pods = {scoped(pod) for pod in base.data['pods']}
        submitted = observations.read_all(raw.get('observations'), pods)
        start = integer(raw.get('from'), '接续起始波次', 1, len(inputs['waves']))
        inherited = parent['result']['waves'][:start - 1]
        if any(row['status'] != 'completed' for row in inherited):
            raise InputError('接续起点之前存在未完成的波次')
        effective = inputs.get('observations', []) + submitted
        continued = dict(inputs, parent=key, **{'from': start}, observations=effective)
        state, rows = self.resume(continued)
        if rows != inherited:
            raise IntegrityError('父档案的历史波次与重算结果不同')
        result = rehearsal.simulate(base, inputs['waves'], inputs['pressure'], effective,
                                    state, start, rows)
        payload = dict(inputs=continued, result=result)
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def bundle(self, key):
        record = self.get(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        base = self.input(inputs['snapshot'])
        if inputs.get('parent') is None:
            result = rehearsal.simulate(base, inputs['waves'], inputs['pressure'])
        else:
            state, rows = self.resume(inputs)
            result = rehearsal.simulate(base, inputs['waves'], inputs['pressure'],
                                        inputs.get('observations', ()), state, inputs['from'], rows)
        return {'id': key, 'matches': result == record['result'], 'result': result}
