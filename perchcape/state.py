from dataclasses import dataclass, replace

from .errors import InputError
from .fields import array, integer, obj, text, texts
from .identity import scoped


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
    source: str | None = None

    @classmethod
    def from_snapshot(cls, snapshot, offline):
        replicas = {scoped(p): Replica(p, p['node'], 0 if p['ready'] else None)
                    for p in snapshot.data['pods']}
        return cls(replicas, set(offline), set(), source=snapshot.id)

    def branch(self, targets):
        return replace(self, replicas=dict(self.replicas), drained=self.drained | set(targets))

    def advanced(self, minute):
        return replace(self, minute=minute)

    def is_ready(self, replica):
        return replica.node not in self.offline and replica.ready(self.minute)

    def snapshot(self):
        """A detached, JSON-shaped checkpoint a later evaluation can resume from."""
        return dict(
            snapshot=self.source,
            minute=self.minute,
            offline=sorted(self.offline),
            drained=sorted(self.drained),
            replicas=[dict(pod=key, node=replica.node, ready_at=replica.ready_at,
                           ready=replica.ready(self.minute), generation=replica.generation)
                      for key, replica in sorted(self.replicas.items())],
        )

    @classmethod
    def resume(cls, raw, snapshot):
        """Rebuild a state from a checkpoint, resolving Pod records from the snapshot.

        The checkpoint is bound to the snapshot it was taken from, so a plan can
        start from a prior wave without inheriting another plan's mutations.
        """
        data = obj(raw, '起始状态')
        if data.get('snapshot') is not None and data['snapshot'] != snapshot.id:
            raise InputError('起始状态来自另一份快照')
        known_nodes = snapshot.by('nodes')
        known_pods = {scoped(pod): pod for pod in snapshot.data['pods']}
        replicas = {}
        for entry in array(data.get('replicas'), '起始状态替身'):
            record = obj(entry, '起始状态替身')
            key = text(record.get('pod'), '替身标识')
            if key in replicas:
                raise InputError(f'起始状态含重复替身 {key}')
            if key not in known_pods:
                raise InputError(f'起始状态引用了未知 Pod {key}')
            node = text(record.get('node'), '替身节点')
            if node not in known_nodes:
                raise InputError(f'起始状态引用了未知节点 {node}')
            ready_at = record.get('ready_at')
            if ready_at is not None:
                ready_at = integer(ready_at, '替身就绪分钟', 0, 10_080)
            replicas[key] = Replica(known_pods[key], node, ready_at,
                                    integer(record.get('generation', 0), '替身代次'))
        offline = set(texts(data.get('offline', []), '不可用节点'))
        drained = set(texts(data.get('drained', []), '已撤离节点'))
        unknown = (offline | drained) - known_nodes.keys()
        if unknown:
            raise InputError(f'起始状态引用了未知节点 {", ".join(sorted(unknown))}')
        return cls(replicas, offline, drained, integer(data.get('minute'), '起始分钟', 0, 10_080),
                   source=snapshot.id)
