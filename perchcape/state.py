from copy import copy
from dataclasses import dataclass, replace

from . import clock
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
    schedule: dict = None

    @classmethod
    def from_snapshot(cls, snapshot, offline, schedule=None):
        replicas = {scoped(p): Replica(p, p['node'], 0 if p['ready'] else None)
                    for p in snapshot.data['pods']}
        empty = dict(origin=0, windows=[])
        return cls(replicas, set(offline), set(), schedule=schedule or empty)

    def branch(self, targets):
        return replace(self, replicas=copy(self.replicas), drained=self.drained | set(targets))

    def is_ready(self, replica):
        return replica.node not in self.offline and replica.ready(self.minute)

    def wall_clock(self, minute=None):
        """把时轴分钟翻译为 HH:MM(+日)；origin 只用于展示，预算仍按整数分钟计算。"""
        mark = self.minute if minute is None else minute
        return clock.format_clock(self.schedule['origin'] + mark)

    def windows_for(self, node):
        """约束某个节点的全部窗口。"""
        return [window for window in self.schedule['windows'] if node in window['nodes']]

    def open_windows(self, minute=None):
        """某一分钟处于打开状态的窗口名称（半开约定：close 分钟已关闭）。"""
        mark = self.minute if minute is None else minute
        return sorted(window['name'] for window in self.schedule['windows'] if clock.is_open(window, mark))

    def closed_windows(self, nodes, minute=None):
        """返回导致目标此刻无法开工的窗口事实，供阻断证据与可开工区间使用。"""
        mark = self.minute if minute is None else minute
        rows = []
        for node in sorted(nodes):
            for window in self.windows_for(node):
                if not clock.is_open(window, mark):
                    rows.append(dict(node=node, window=window['name'],
                                     next_open=clock.next_open(window, mark),
                                     next_open_clock=self.wall_clock(clock.next_open(window, mark))))
        return rows
