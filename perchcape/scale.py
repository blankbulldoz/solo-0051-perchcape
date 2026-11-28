"""低峰服务缩容边界申报与缩容预演。

缩容与撤离的关键时滞：缩容步骤立即改变工作负载期望副本数（百分比预算的分母
随之变化），但真实副本在 lag 分钟后才消失；消失前它仍占用原节点容量并继续贡献
就绪数。先缩哪一个成员决定了新一波撤离开始时哪些节点已经腾出容量。
"""
from copy import copy
from dataclasses import dataclass, field

from .errors import InputError
from .fields import array, integer, obj, text, texts
from .identity import scoped


@dataclass
class ScaleState:
    """缩容过程中的期望数覆盖与真实副本生命周期。"""
    desired: dict
    pending: dict = field(default_factory=dict)   # pod -> 计划消失分钟
    gone: set = field(default_factory=set)
    approved: list = field(default_factory=list)

    def fork(self):
        return ScaleState(copy(self.desired), copy(self.pending), set(self.gone),
                          [dict(step) for step in self.approved])

    @classmethod
    def start(cls, workloads, normalized):
        state = cls(desired={key: item['desired'] for key, item in workloads.items()},
                    approved=list(normalized['steps']))
        return state

    def apply_steps(self):
        """第 0 分钟登记全部缩容：期望数立即下降，真实副本排队等待消失。"""
        events = []
        for step in self.approved:
            workload, member, lag = step['workload'], step['pod'], step['lag']
            if self.desired[workload] <= 0:
                raise InputError(f'{workload} 已无期望副本可缩')
            self.desired[workload] -= 1
            self.pending[member] = lag
            events.append(dict(pod=member, workload=workload, minute=0,
                               desired_after=self.desired[workload], vanish_at=lag))
        return events

    def advance(self, replicas, minute):
        """到点让真实副本消失：腾出容量且不再贡献就绪数。"""
        due = sorted((member for member, at in self.pending.items() if at <= minute),
                     key=lambda member: (self.pending[member], member))
        vanished = []
        for member in due:
            replica = replicas.pop(member, None)
            del self.pending[member]
            self.gone.add(member)
            if replica is not None:
                vanished.append(dict(pod=member, node=replica.node, minute=minute,
                                     request=replica.pod['request']))
        return vanished

    def workload_desired(self, owners):
        return sum(self.desired[key] for key in owners)


def read_plan(raw, snapshot):
    plan = obj(raw, '缩容方案')
    steps_raw = array(plan.get('steps'), '缩容步骤')
    if not steps_raw or len(steps_raw) > 64:
        raise InputError('请输入 1–64 个缩容步骤')
    boundary_raw = obj(plan.get('boundary', {}), '缩容边界')
    boundary = {}
    if 'members' in boundary_raw:
        boundary['members'] = texts(boundary_raw['members'], '允许缩容成员')
    if 'zones' in boundary_raw:
        boundary['zones'] = texts(boundary_raw['zones'], '允许缩容分区')

    pods = snapshot.by('pods')
    workloads = snapshot.by('workloads')
    nodes = snapshot.by('nodes')
    steps = []
    seen = set()
    for entry in steps_raw:
        item = obj(entry, '缩容步骤')
        namespace = text(item.get('namespace', 'default'), '命名空间')
        workload = text(item.get('workload'), '缩容工作负载')
        workload_key = workload if '/' in workload else f'{namespace}/{workload}'
        if workload_key not in workloads:
            raise InputError(f'缩容引用了未知工作负载 {workload_key}')
        member = text(item.get('pod'), '缩容成员')
        if member not in pods:
            raise InputError(f'缩容引用了未知成员 {member}')
        pod = pods[member]
        if pod['mode'] != 'managed':
            raise InputError(f'成员 {member} 不是托管副本，不能申报缩容')
        owner = f'{pod["namespace"]}/{pod["owner"]}' if pod['owner'] else None
        if owner != workload_key:
            raise InputError(f'成员 {member} 不属于工作负载 {workload_key}')
        if 'members' in boundary and member not in boundary['members']:
            raise InputError(f'成员 {member} 不在申报的允许缩容名单内')
        zone = nodes[pod['node']]['zone']
        if 'zones' in boundary and zone not in boundary['zones']:
            raise InputError(f'成员 {member} 位于区 {zone}，不在申报的允许缩容分区内')
        if member in seen:
            raise InputError(f'成员 {member} 被重复申报缩容')
        seen.add(member)
        lag = integer(item.get('lag', 0), '副本消失滞后分钟', 0, 10_080)
        steps.append(dict(workload=workload_key, pod=member, lag=lag))
    return dict(steps=steps, boundary=boundary)


def _initial_replicas(snapshot):
    from .state import Replica
    return {scoped(pod): Replica(pod, pod['node'], 0 if pod['ready'] else None)
            for pod in snapshot.data['pods']}


def preview(snapshot, normalized):
    """逐步骤试跑缩容，保留每一步的期望数、真实就绪数与分区情况。

    申报在第 0 分钟生效：期望数立刻改变；lag 为 0 的成员在撤离窗口开始前消失，
    其余成员在到达 lag 分钟前仍是占容量、算就绪的真实副本。
    """
    nodes = snapshot.by('nodes')
    pods = snapshot.by('pods')
    scale = ScaleState.start(snapshot.by('workloads'), normalized)
    replicas = _initial_replicas(snapshot)
    steps = []
    for index, step in enumerate(normalized['steps'], start=1):
        workload, member, lag = step['workload'], step['pod'], step['lag']
        before = scale.desired[workload]
        scale.desired[workload] -= 1
        scale.pending[member] = lag
        steps.append(dict(
            index=index, pod=member, workload=workload,
            zone=nodes[pods[member]['node']]['zone'],
            desired_before=before, desired_after=before - 1,
            ready=_workload_ready(replicas, scale, workload),
            zones=_workload_zones(replicas, scale, nodes, workload),
            vanish_at=lag,
        ))
    end_minute = max((step['vanish_at'] for step in steps), default=0)
    census = {workload: dict(desired=scale.desired[workload],
                             ready=len(_workload_ready(replicas, scale, workload)),
                             zones=_workload_zones(replicas, scale, nodes, workload))
              for workload in scale.desired}
    return dict(boundary=normalized['boundary'], steps=steps,
                end_minute=end_minute, census=census)


def _members(replicas, scale, workload):
    for key, replica in replicas.items():
        pod = replica.pod
        if pod['mode'] != 'managed' or not pod['owner']:
            continue
        if f'{pod["namespace"]}/{pod["owner"]}' != workload:
            continue
        if key in scale.gone:
            continue
        yield key, replica


def _workload_ready(replicas, scale, workload):
    return sorted(key for key, replica in _members(replicas, scale, workload)
                  if replica.ready_at is not None)


def _workload_zones(replicas, scale, nodes, workload):
    zones = {}
    for key, replica in _members(replicas, scale, workload):
        row = zones.setdefault(nodes[replica.node]['zone'],
                               dict(ready=0, warming=0, retiring=0))
        if key in scale.pending:
            row['retiring'] += 1
        elif replica.ready_at is not None:
            row['ready'] += 1
        else:
            row['warming'] += 1
    return zones
