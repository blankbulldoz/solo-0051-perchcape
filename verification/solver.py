"""独立的整波落位穷举校验器。

与生产包的 ``perchcape.placement`` / ``perchcape.candidates`` 完全隔离：
本模块不导入任何放置或候选相关的生产代码，只消费经过 ``perchcape.snapshot``
规范化后的快照字典，并依据 PROJECT_SPEC.md 重新实现全部落位约束，再用带回溯
的穷举搜索给出确定结论。

结论只有两种确定含义：

* ``feasible`` —— 找到了一个满足全部硬约束的整波落位，搜索空间被完整枚举；
* ``infeasible`` —— 搜索空间被完整枚举且没有任何完整排法，即输入必然受阻。

因此它能把“确实无解”和“生产贪心策略没找到排法”区分开：
生产策略报 ``no_placement`` 而本模块返回 ``feasible`` 时，属于策略遗漏，
而不是输入无解。

约束（与栖岬 Schema 1 模型边界逐条对应，均为硬条件）：

1. 撤离目标节点对本波替身关闭（drained），压力 offline 节点同样关闭；
2. 节点 schedulable=false 关闭；
3. node_selector 标签必须全部匹配；
4. 节点污点若未被 tolerations 容忍则不可落；
5. Pod 引用的每个卷，其可挂载区必须包含节点 zone；
6. 扣除本波之前的常驻占用与压力预留后，CPU、内存、Pod 槽位仍需足够。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Request:
    cpu: int
    memory: int
    slots: int = 1

    def __add__(self, other):
        return Request(self.cpu + other.cpu, self.memory + other.memory,
                       self.slots + other.slots)

    def __sub__(self, other):
        return Request(self.cpu - other.cpu, self.memory - other.memory,
                       self.slots - other.slots)


def _request(pod):
    return Request(pod['request']['cpu'], pod['request']['memory'], 1)


def _selector_matches(labels, selector):
    return all(labels.get(key) == value for key, value in selector.items())


def _volume_ok(pod, node, volumes):
    namespace = pod['namespace']
    for name in pod['volumes']:
        if node['zone'] not in volumes[f'{namespace}/{name}']['zones']:
            return False
    return True


def _taints_ok(pod, node):
    return not (set(node['taints']) - set(pod['tolerations']))


class _Board:
    """一次整波搜索的可变资源板，用撤销栈支持回溯。"""

    def __init__(self, nodes, static_residents, reserves):
        self.node_order = sorted(nodes)
        self.capacity = {name: Request(nodes[name]['capacity']['cpu'],
                                       nodes[name]['capacity']['memory'],
                                       nodes[name]['capacity']['slots'])
                         for name in self.node_order}
        self.free = dict(self.capacity)
        self.reserves = reserves
        for pod, node in static_residents:
            self._apply(node, _request(pod), sign=-1)

    def _apply(self, node, amount, sign):
        current = self.free[node]
        self.free[node] = Request(current.cpu + sign * amount.cpu,
                                  current.memory + sign * amount.memory,
                                  current.slots + sign * amount.slots)

    def consume(self, node, amount):
        self._apply(node, amount, -1)

    def release(self, node, amount):
        self._apply(node, amount, +1)

    def fits(self, node, amount):
        free = self.free[node]
        reserve = self.reserves.get(node, Request(0, 0, 0))
        return (free.cpu - reserve.cpu >= amount.cpu
                and free.memory - reserve.memory >= amount.memory
                and free.slots - reserve.slots >= amount.slots)


class ExhaustiveSolver:
    """对单个波次的全部待迁托管 Pod 做完整枚举。"""

    def __init__(self, snapshot, targets, pressure=None):
        pressure = pressure or {}
        self.nodes = {node['name']: node for node in snapshot['nodes']}
        self.volumes = {f"{v['namespace']}/{v['name']}": v for v in snapshot['volumes']}
        self.offline = set(pressure.get('offline', ()))
        self.drained = set(targets)
        reserves = {}
        for name, value in (pressure.get('reserves') or {}).items():
            reserves[name] = Request(value.get('cpu', 0), value.get('memory', 0),
                                     value.get('slots', 0))
        self.reserves = reserves
        moving, residents = self._partition(snapshot)
        self.moving = moving
        self.board = _Board(self.nodes, residents, reserves)

    def _partition(self, snapshot):
        moving, residents = [], []
        for pod in snapshot['pods']:
            if pod['node'] in self.drained and pod['mode'] == 'managed':
                # 本波待迁：从原节点释放，交给搜索重新落位，不计入常驻占用。
                moving.append(pod)
            elif pod['node'] in self.drained:
                # 撤离节点上的 daemon/pinned：该节点已关闭，其容量本就不可用，跳过。
                continue
            else:
                # 未撤离节点上的所有 Pod 都是占容量的常驻负载。
                residents.append((pod, pod['node']))
        moving.sort(key=lambda pod: f"{pod['namespace']}/{pod['name']}")
        return moving, residents

    def _closed(self, node):
        return (node in self.offline or node in self.drained
                or not self.nodes[node]['schedulable'])

    def eligible_nodes(self, pod, board=None):
        """独立复算的候选节点列表，供报告展示“每个 Pod 都有候选”。

        默认在搜索开始前的初始资源板上计算（反映输入本身的候选情况）；
        回溯过程中可传入当前 board 做动态可行性判断。
        """
        board = board or self.board
        result = []
        for name in self.board.node_order:
            node = self.nodes[name]
            reasons = []
            if self._closed(name):
                reasons.append('closed')
            if not _selector_matches(node['labels'], pod['node_selector']):
                reasons.append('node_selector')
            if not _taints_ok(pod, node):
                reasons.append('taints')
            if not _volume_ok(pod, node, self.volumes):
                reasons.append('volume_zone')
            if not board.fits(name, _request(pod)):
                reasons.append('resources')
            if not reasons:
                result.append(name)
        return result

    def static_candidates(self):
        """在搜索前的初始资源板上，逐 Pod 复算静态候选（用于报告与排序）。"""
        return {self._key(pod): self.eligible_nodes(pod) for pod in self.moving}

    def solve(self, node_limit=None):
        """完整回溯搜索。

        node_limit 用于压力测试时给搜索加上界；正式案例为 None，表示不设限。
        返回 (status, assignment, stats)。status 仅在触发 node_limit 时为
        ``unknown``，完整枚举后必为 ``feasible`` 或 ``infeasible``。
        """
        candidates = self.static_candidates()
        stats = {'pods': len(self.moving), 'nodes': len(self.nodes),
                 'backtracks': 0, 'nodes_visited': 0, 'cutoff': False}
        # 静态候选为空是确定无解，不是搜索截断。
        if any(not row for row in candidates.values()):
            return 'infeasible', None, stats

        order = sorted(self.moving, key=lambda pod: (len(candidates[self._key(pod)]),
                                                     -_request(pod).memory,
                                                     -_request(pod).cpu,
                                                     self._key(pod)))
        assignment = {}

        def search(index):
            stats['nodes_visited'] += 1
            if node_limit is not None and stats['nodes_visited'] > node_limit:
                stats['cutoff'] = True
                return False
            if index == len(order):
                return True
            pod = order[index]
            key, amount = self._key(pod), _request(pod)
            for node in candidates[key]:
                if self.board.fits(node, amount):
                    self.board.consume(node, amount)
                    assignment[key] = node
                    if search(index + 1):
                        return True
                    del assignment[key]
                    self.board.release(node, amount)
                    stats['backtracks'] += 1
            return False

        found = search(0)
        if stats['cutoff']:
            return 'unknown', None, stats
        if found:
            return 'feasible', dict(sorted(assignment.items())), stats
        return 'infeasible', None, stats

    @staticmethod
    def _key(pod):
        return f"{pod['namespace']}/{pod['name']}"


def solve_wave(snapshot, targets, pressure=None, node_limit=None):
    """便捷入口：返回状态、整波落位（或 None）与统计信息。"""
    return ExhaustiveSolver(snapshot, targets, pressure).solve(node_limit)
