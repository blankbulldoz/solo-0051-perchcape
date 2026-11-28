from . import RULESET, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError, MissingError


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

    def has_snapshot(self, key):
        try:
            self.input(key)
        except MissingError:
            return False
        return True

    def record(self, key, plan, pressure):
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        # 登记共享快照引用，使多档案共用的快照在迁移与核对中可追踪。
        self.store.link(identity, base.id)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if fingerprint(payload) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key):
        record = self.get(key)
        snapshot_id = record['inputs']['snapshot']
        if not self.has_snapshot(snapshot_id):
            # 证据本身仍可下载（旧值班台诉求），但缺失的原始快照不得伪造。
            return {'id': key, 'evidence': record, 'snapshot': None,
                    'replayable': False, 'reason': 'missing_snapshot',
                    'missing_snapshot': snapshot_id}
        return {'id': key, 'evidence': record, 'snapshot': self.input(snapshot_id).data,
                'replayable': True, 'reason': None, 'missing_snapshot': None}

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_id = inputs['snapshot']
        if not self.has_snapshot(snapshot_id):
            # 没有原始快照的档案不能被当作可复演：明确返回状态而非猜测结果。
            return {'id': key, 'matches': None, 'replayable': False,
                    'reason': 'missing_snapshot', 'missing_snapshot': snapshot_id}
        snapshot_used = self.input(snapshot_id)
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'replayable': True,
                'reason': None, 'missing_snapshot': None, 'result': result}
