from copy import copy
from dataclasses import dataclass, replace

from .identity import scoped
from .scale import ScaleState


@dataclass(frozen=True)
class Replica:
    pod: dict
    node: str
    ready_at: int | None
    generation: int = 0

    def ready(self, minute):
        return self.ready_at is not None and self.ready_at <= minute

    def replace_on(self, node, minute, warmup):
        return replace(self, node=node, ready_at=minute + warmup, generation=self.generation + 1)


@dataclass
class State:
    replicas: dict
    offline: set
    drained: set
    minute: int = 0
    scale: ScaleState | None = None

    @classmethod
    def from_snapshot(cls, snapshot, offline, scale=None):
        replicas = {scoped(p): Replica(p, p['node'], 0 if p['ready'] else None)
                    for p in snapshot.data['pods']}
        return cls(replicas, set(offline), set(), scale=scale)

    def branch(self, targets):
        return replace(self, replicas=copy(self.replicas),
                       drained=self.drained | set(targets),
                       scale=self.scale.fork() if self.scale is not None else None)

    def is_ready(self, replica):
        if self.scale is not None and scoped(replica.pod) in self.scale.gone:
            return False
        return replica.node not in self.offline and replica.ready(self.minute)
