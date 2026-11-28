from dataclasses import asdict

from .nodes import capacity
from .pods import request
from .resources import Resources


class NodeCapacity:
    """逐节点三维承载核算。

    实际空闲（free）= 承载 - 已绑定请求 - 时刻生效的维护承诺。没有承诺台账时
    保留旧的静态 reserves 单次预留输入，原余量遍历行为不变。
    """

    def __init__(self, nodes, replicas, reserves=None, ledger=None, minute=0):
        self.limit = {name: capacity(node) for name, node in nodes.items()}
        self.used = dict.fromkeys(nodes, Resources())
        self.reserves = reserves or {}
        self.ledger = ledger
        self.minute = minute
        for replica in replicas:
            self.consume(replica.node, request(replica.pod))

    def consume(self, name, amount):
        self.used[name] = self.used[name] + amount

    def static_reserve(self, name):
        return self.reserves.get(name, Resources())

    def committed(self, name):
        """该节点在当前分钟被承诺占用的总量；过期与撤回承诺不产生占用。

        存在承诺台账时由台账接管余量扣减，静态单次预留不再叠加，避免重复计数。
        """
        if self.ledger is not None and self.ledger.commitments:
            return self.ledger.reserve(name, self.minute)
        return self.static_reserve(name)

    def available(self, name):
        return self.limit[name] - self.used[name] - self.committed(name)

    def commitment_detail(self, name):
        if not (self.ledger is not None and self.ledger.commitments):
            return []
        return [dict(case=item.case, start=item.start, end=item.end,
                     reserve=asdict(item.reserve))
                for item in self.ledger.active(name, self.minute)]

    def details(self, name):
        committed = self.committed(name)
        result = {kind: asdict(value) for kind, value in (
            ('capacity', self.limit[name]), ('used', self.used[name]),
            ('reserve', committed), ('free', self.available(name)))}
        if self.ledger is not None and self.ledger.commitments:
            rows, withdrawn = self.ledger.segment_details(name)
            result['commitments'] = self.commitment_detail(name)
            result['commitment_segments'] = rows
            result['withdrawn_commitments'] = withdrawn
            result['overlaps'] = self.ledger.overlaps(name, self.minute)
        return result
