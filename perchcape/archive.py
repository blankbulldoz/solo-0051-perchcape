from . import RULESET, rehearsal, scenario, snapshot, timeslice
from .canonical import fingerprint
from .errors import InputError, IntegrityError, MissingError
from .observations import read_bundle
from .timeslice import OverlapError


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

    def freeze_observations(self, raw):
        bundle = read_bundle(raw)
        key = fingerprint(bundle)
        self.store.put('observations', key, bundle)
        return {'id': key, **bundle}

    def observations(self, key):
        raw = self.store.get('observations', key)
        if fingerprint(raw) != key:
            raise IntegrityError('观测集合内容摘要与引用不同')
        return read_bundle(raw)

    def assemble_slices(self, key):
        bundle = self.observations(key)
        try:
            report = timeslice.assemble(bundle)
        except OverlapError as exc:
            raise InputError(f'观测时间线互相矛盾：{exc}') from exc
        payload = dict(observations=key, ruleset=RULESET, report=report)
        identity = fingerprint(payload)
        self.store.put('timeslices', identity, payload)
        return {'id': identity, **payload}

    def get_slices(self, key):
        payload = self.store.get('timeslices', key)
        if fingerprint(payload) != key:
            raise IntegrityError('时间切片档案摘要与引用不同')
        return {'id': key, **payload}

    def replay_slices(self, key):
        record = self.get_slices(key)
        if record['ruleset'] != RULESET:
            raise IntegrityError('时间切片使用了不同的规则版本')
        report = timeslice.assemble(self.observations(record['observations']))
        return {'id': key, 'matches': report == record['report'], 'report': report}

    def freeze_slice_snapshot(self, slice_key, start):
        """把某个可证明时刻的切片版本冻结成可用于预演的 Schema 1 快照。"""
        record = self.get_slices(slice_key)
        chosen = next((entry for entry in record['report']['slices']
                       if entry['range']['start'] == start), None)
        if chosen is None:
            raise MissingError(f'时间切片 {slice_key} 中没有起点为 {start} 的切片')
        if chosen['status'] != 'reliable':
            raise InputError('候选切片证据不足，不能冻结为预演输入')
        data = chosen['snapshot']['data']
        if fingerprint(data) != chosen['snapshot']['id']:
            raise IntegrityError('切片快照内容摘要与证据不同')
        self.store.put('snapshots', data_id := fingerprint(data), data)
        return {'id': data_id, 'slice': slice_key, 'range': chosen['range'], **data}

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
