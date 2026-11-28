from dataclasses import asdict

from .nodes import capacity
from .pods import request
from .resources import Resources


class NodeCapacity:
    def __init__(self, nodes, replicas, reserves):
        self.limit = {name: capacity(node) for name, node in nodes.items()}
        self.used = dict.fromkeys(nodes, Resources())
        self.reserves = reserves
        for replica in replicas:
            self.consume(replica.node, request(replica.pod))

    def consume(self, name, amount):
        self.used[name] = self.used[name] + amount

    def release(self, name, amount):
        self.used[name] = self.used[name] - amount

    def available(self, name):
        return self.limit[name] - self.used[name] - self.reserves.get(name, Resources())

    def details(self, name):
        return {kind: asdict(value) for kind, value in (
            ('capacity', self.limit[name]), ('used', self.used[name]),
            ('reserve', self.reserves.get(name, Resources())), ('free', self.available(name)))}
