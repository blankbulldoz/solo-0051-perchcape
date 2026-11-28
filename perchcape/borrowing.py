"""紧急借用：从可清退的低优先级 Pod 腾挪资源，并受服务影响上限约束。

这是纯离线试算：模块只在副本状态上做减法并重新放置，从不连接或修改真实集群。
选择顺序在所有满足条件的清退子集里先最小化触及的最高影响级别（保住高影响服务），
再比较清退副本数与释放资源总量（清退代价），最后以对象标识保证确定性。
"""
from dataclasses import replace
from itertools import combinations

from . import budget_policy
from .budget_policy import matches, threshold
from .capacity import NodeCapacity
from .errors import InputError
from .fields import array, obj, text
from .identity import scoped
from .placement import assign
from .pods import request
from .resources import Resources, total

IMPACT_LEVELS = ('low', 'medium', 'high')
IMPACT_RANK = {'low': 0, 'medium': 1, 'high': 2}
MAX_RECLAIMABLE = 16
MAX_ATTEMPTS = 12


def read(raw, snapshot):
    if raw is None:
        return None
    data = obj(raw, '紧急借用')
    known_pods = snapshot.by('pods')
    entries = []
    seen = set()
    for item in array(data.get('reclaimable', []), '可清退名单'):
        row = obj(item, '可清退条目')
        key = text(row.get('pod'), '可清退 Pod 标识')
        if key not in known_pods:
            raise InputError(f'可清退条目引用未知 Pod {key}')
        if key in seen:
            raise InputError(f'可清退名单重复包含 {key}')
        pod = known_pods[key]
        if pod['mode'] != 'managed':
            raise InputError(f'{key} 不是托管 Pod，不能清退')
        impact = text(row.get('impact', 'low'), '影响级别')
        if impact not in IMPACT_LEVELS:
            raise InputError('影响级别必须是 low、medium 或 high')
        seen.add(key)
        entries.append(dict(pod=key, impact=impact))
    if len(entries) > MAX_RECLAIMABLE:
        raise InputError(f'可清退名单至多 {MAX_RECLAIMABLE} 个 Pod')
    caps = [budget_policy.read(entry) for entry in array(data.get('caps', []), '服务影响上限')]
    cap_keys = [scoped(cap) for cap in caps]
    if len(set(cap_keys)) != len(cap_keys):
        raise InputError('服务影响上限含重复对象')
    if not entries and caps:
        raise InputError('声明服务影响上限时必须同时给出可清退名单')
    if not entries:
        return None
    return dict(reclaimable=sorted(entries, key=lambda entry: entry['pod']),
                caps=sorted(caps, key=scoped))


def _cap_rows(branch, workloads, caps, subset):
    rows = []
    for cap in caps:
        selected = {key: replica for key, replica in branch.replicas.items()
                    if matches(cap, replica.pod)}
        owners = {f'{replica.pod["namespace"]}/{replica.pod["owner"]}'
                  for replica in selected.values()}
        desired = sum(workloads[key]['desired'] for key in owners)
        minimum = threshold(cap, desired)
        ready = sorted(key for key, replica in selected.items() if branch.is_ready(replica))
        lost = sorted(set(ready).intersection(subset))
        rows.append(dict(cap=scoped(cap), desired=desired, minimum=minimum, ready=len(ready),
                         after=len(ready) - len(lost), lost=lost,
                         allowed=len(ready) - len(lost) >= minimum))
    return rows


def _eligible(branch, plan):
    ranks = {entry['pod']: IMPACT_RANK[entry['impact']] for entry in plan['reclaimable']}
    keys = []
    for key in sorted(ranks):
        replica = branch.replicas.get(key)
        if replica is None:
            continue
        if replica.node in branch.drained or replica.node in branch.offline:
            continue
        keys.append(key)
    return keys, ranks


def _freed(branch, subset):
    amounts = {}
    for key in subset:
        node = branch.replicas[key].node
        amounts[node] = amounts.get(node, Resources()) + request(branch.replicas[key].pod)
    by_node = {node: dict(cpu=value.cpu, memory=value.memory, slots=value.slots)
               for node, value in sorted(amounts.items())}
    combined = total(amounts.values())
    return by_node, dict(cpu=combined.cpu, memory=combined.memory, slots=combined.slots)


def _free_after(branch, nodes, reserves, touched):
    capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)
    return [dict(node=name, **capacity.details(name)['free']) for name in touched]


def _rank(branch, ranks, subset):
    freed_cpu = sum(request(branch.replicas[key].pod).cpu for key in subset)
    freed_mem = sum(request(branch.replicas[key].pod).memory for key in subset)
    return (max(ranks[key] for key in subset), len(subset), freed_cpu, freed_mem,
            tuple(sorted(subset)))


def attempt_borrow(snapshot, branch, moving, reserves, plan, first_blocker):
    """在整波普通落位失败后，枚举可清退子集寻找可复演的借用安排。"""
    nodes = snapshot.by('nodes')
    workloads = snapshot.by('workloads')
    caps = plan['caps']
    keys, ranks = _eligible(branch, plan)
    attempts = [dict(pods=[], code=first_blocker['code'], pod=first_blocker.get('pod'))]
    best = None
    for width in range(1, len(keys) + 1):
        for subset_keys in combinations(keys, width):
            subset = set(subset_keys)
            rows = _cap_rows(branch, workloads, caps, subset)
            violated = [row['cap'] for row in rows if not row['allowed']]
            if violated:
                if len(attempts) < MAX_ATTEMPTS:
                    attempts.append(dict(pods=sorted(subset), code='impact_cap', caps=violated))
                continue
            borrowed = replace(branch, replicas=dict(branch.replicas),
                               reclaimed=set(branch.reclaimed) | subset)
            for key in subset:
                del borrowed.replicas[key]
            moves, blocker = assign(snapshot, borrowed, moving, reserves)
            if blocker:
                if len(attempts) < MAX_ATTEMPTS:
                    attempts.append(dict(pods=sorted(subset), code=blocker['code'],
                                         pod=blocker.get('pod')))
                continue
            rank = _rank(branch, ranks, subset)
            if best is None or rank < best[0]:
                best = (rank, subset, borrowed, moves, rows)
    if best is None:
        return None, None, dict(status='blocked', reclaimed=[], lost_ready=[],
                                freed=dict(by_node={}, total=dict(cpu=0, memory=0, slots=0)),
                                caps=[], free_after=[], attempts=attempts)
    _, subset, borrowed, moves, rows = best
    by_node, freed_total = _freed(branch, subset)
    reclaimed = []
    for key in sorted(subset):
        replica = branch.replicas[key]
        reclaimed.append(dict(pod=key, node=replica.node, impact=next(
            entry['impact'] for entry in plan['reclaimable'] if entry['pod'] == key),
            ready=branch.is_ready(replica),
            workload=replica.pod['owner'], request=replica.pod['request']))
    touched = sorted({entry['node'] for entry in reclaimed}
                     | {move['to_node'] for move in moves})
    facts = dict(
        status='completed', reclaimed=reclaimed,
        lost_ready=sorted(entry['pod'] for entry in reclaimed if entry['ready']),
        freed=dict(by_node=by_node, total=freed_total), caps=rows,
        free_after=_free_after(borrowed, nodes, reserves, touched), attempts=attempts)
    return borrowed, moves, facts
