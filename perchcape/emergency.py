from . import RULESET, failover, failover_policy
from .canonical import fingerprint
from .errors import IntegrityError

FAILOVER_RULESET = 'perchcape-failover-1'


class EmergencyArchive:
    """临时切区证据档案：原快照只读，策略与结果整体冻结并可复算。"""

    def __init__(self, store):
        self.store = store

    def record(self, archive, snapshot_key, raw):
        snapshot = archive.input(snapshot_key)
        policy = failover_policy.read(raw, snapshot)
        inputs = dict(snapshot=snapshot.id, policy=policy,
                      ruleset=FAILOVER_RULESET, base_ruleset=RULESET)
        payload = dict(inputs=inputs, result=failover.simulate(snapshot, policy))
        identity = fingerprint(payload)
        self.store.put('emergencies', identity, payload)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('emergencies', key)
        if fingerprint(payload) != key:
            raise IntegrityError('应急档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key, archive):
        record = self.get(key)
        return dict(evidence=record, snapshot=archive.input(record['inputs']['snapshot']).data)

    def replay(self, key, archive):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != FAILOVER_RULESET:
            raise IntegrityError('应急试算使用了不同的规则版本')
        snapshot = archive.input(inputs['snapshot'])
        result = failover.simulate(snapshot, inputs['policy'])
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def list(self):
        return {'ids': self.store.keys('emergencies')}
