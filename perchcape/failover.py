"""临时切区应急的离线试算：先按优先级切区救急，再分阶段回迁。

所有计算基于已冻结快照与应急策略，不连接、不修改真实集群。
规则版本 perchcape-failover-1。
"""
from .budget_policy import matches, threshold
from .capacity import NodeCapacity
from .failover_policy import budget_of, has_profile, priority_of
from .identity import scoped
from .nodes import selector_matches
from .pods import request
from .scenario import reservations
from .state import Replica, State
from .timeline import pending


EMPTY_STRESS = dict(offline=[], reserves={})


def emergency_budgets(snapshot, state, interrupted):
    """回迁期预算视图：离线节点已恢复，救回副本按实际就绪状态计入。

    interrupted 中的副本在新替身回暖前不计就绪，与维护波次的预算口径一致，
    但不把其他在跑副本误判为离线。
    """
    workloads = snapshot.by('workloads')
    rows = []
    interrupted = set(interrupted)
    for budget in snapshot.data['budgets']:
        selected = {key: replica for key, replica in state.replicas.items()
                    if matches(budget, replica.pod)}
        owners = {f'{replica.pod["namespace"]}/{replica.pod["owner"]}'
                  for replica in selected.values()}
        desired = sum(workloads[key]['desired'] for key in owners)
        minimum = threshold(budget, desired)

        def contributes(key, replica):
            if key in interrupted:
                return False
            return replica.node not in state.offline and replica.ready(state.minute)

        ready = sorted(key for key, replica in selected.items() if contributes(key, replica))
        losses = sorted(set(ready) & interrupted)
        after = len(ready) - len(losses)
        # 应急口径直接对照保底门槛：整组离线导致 ready 为 0 时不能因“无损失”而放行。
        rows.append(dict(budget=scoped(budget), desired=desired, minimum=minimum,
                         ready=len(ready), after=after,
                         lost=losses, affected=sorted(set(selected) & interrupted),
                         allowed=after >= minimum))
    return rows


def _profile(policy, pod):
    return policy['workloads'][f'{pod["namespace"]}/{pod["owner"]}']


def _origin(snapshot, key):
    for pod in snapshot.data['pods']:
        if scoped(pod) == key:
            return pod
    return None


def _origin_node(snapshot, key):
    pod = _origin(snapshot, key)
    return pod['node'] if pod else None


def evaluate(pod, node, snapshot, policy, capacity, offline):
    """应急候选资格：调度约束之外，增加跨区延迟预算与可迁卷判定。"""
    name = node['name']
    reasons = []
    if name in offline:
        reasons.append(dict(code='node_offline'))
    if not node['schedulable']:
        reasons.append(dict(code='node_closed'))
    if not selector_matches(node['labels'], pod['node_selector']):
        reasons.append(dict(code='node_selector', required=pod['node_selector']))
    taints = sorted(set(node['taints']) - set(pod['tolerations']))
    if taints:
        reasons.append(dict(code='taints', values=taints))

    volumes = snapshot.by('volumes')
    movable = policy['movable_volumes']
    blocked_volumes = []
    for volume_name in pod['volumes']:
        key = f'{pod["namespace"]}/{volume_name}'
        if node['zone'] in volumes[key]['zones']:
            continue
        spec = movable.get(key)
        if spec is None or node['zone'] not in spec['zones']:
            blocked_volumes.append(volume_name)
    if blocked_volumes:
        reasons.append(dict(code='volume_zone', volumes=blocked_volumes, zone=node['zone'], movable=False))

    if has_profile(policy['workloads'], pod):
        # 矩阵只声明外区；故障区自身（回迁目标）按同区零延迟处理。
        latency = policy['zone_latency'].get(node['zone'], 0)
        bound = budget_of(policy['workloads'], pod)
        if latency > bound:
            reasons.append(dict(code='latency_budget', latency=latency, budget=bound, zone=node['zone']))

    deficit = capacity.available(name).missing(request(pod))
    if deficit:
        reasons.append(dict(code='resources', missing=deficit))
    return {'node': name, 'zone': node['zone'], 'eligible': not reasons, 'reasons': reasons}


def plan_cutover(snapshot, policy):
    """阶段 A：故障区失节点后的应急切区。"""
    nodes = snapshot.by('nodes')
    source_zone = policy['source_zone']
    offline = {name for name, node in nodes.items() if node['zone'] == source_zone}
    state = State.from_snapshot(snapshot, offline)
    capacity = NodeCapacity(nodes, state.replicas.values(), reservations(EMPTY_STRESS))

    impacted = {key: replica for key, replica in state.replicas.items()
                if replica.node in offline}
    abandoned = []
    queued = {}
    for key, replica in impacted.items():
        pod = replica.pod
        if pod['mode'] == 'pinned':
            abandoned.append(dict(pod=key, node=replica.node, mode='pinned',
                                  reason=dict(code='pinned_pod')))
        elif pod['mode'] == 'daemon':
            abandoned.append(dict(pod=key, node=replica.node, mode='daemon',
                                  reason=dict(code='daemon_pod')))
        elif not has_profile(policy['workloads'], pod):
            abandoned.append(dict(pod=key, node=replica.node, mode=pod['mode'],
                                  reason=dict(code='no_emergency_profile')))
        else:
            queued[key] = replica

    def scarcity(key, replica):
        rows = [evaluate(replica.pod, node, snapshot, policy, capacity, offline)
                for node in nodes.values()]
        return sum(1 for row in rows if row['eligible'])

    def order_key(item):
        key, replica = item
        need = request(replica.pod)
        # 优先级数字越小越高；同级先安置候选更少、请求更大的副本。
        return (priority_of(policy['workloads'], replica.pod), scarcity(key, replica),
                -need.memory, -need.cpu, key)

    moves = []
    candidates_by_pod = {}
    for key, replica in sorted(queued.items(), key=order_key):
        pod = replica.pod
        # 逐个安置后余量变化，每个副本安置前重算资格。
        rows = [evaluate(pod, node, snapshot, policy, capacity, offline)
                for node in nodes.values()]
        candidates_by_pod[key] = rows
        fits = [row for row in rows if row['eligible']]
        if not fits:
            # 保留每个候选节点的阻断原因，便于值班人区分延迟、卷与容量壁垒。
            reason_codes = sorted({reason['code'] for row in rows for reason in row['reasons']})
            primary = next((reason for row in rows for reason in row['reasons']
                            if reason['code'] in ('latency_budget', 'volume_zone')),
                           rows[0]['reasons'][0])
            abandoned.append(dict(pod=key, node=replica.node, mode=pod['mode'], reason=primary,
                                  reason_codes=reason_codes,
                                  candidates=[{'node': row['node'], 'zone': row['zone'],
                                               'reasons': row['reasons']} for row in rows
                                              if not row['eligible']]))
            continue

        def preference(row):
            free = capacity.available(row['node'])
            # 同资格下优先低延迟区，再选余量小的节点以保留大块余量，结果确定。
            return (policy['zone_latency'].get(row['zone'], 0), -free.memory, -free.cpu,
                    -free.slots, row['node'])

        chosen = min(fits, key=preference)
        node = chosen['node']
        workload = snapshot.by('workloads')[f'{pod["namespace"]}/{pod["owner"]}']
        replacement = replica.replace_on(node, 0, workload['warmup'])
        state.replicas[key] = replacement
        capacity.consume(node, request(pod))

        volume_events = []
        volumes = snapshot.by('volumes')
        for volume_name in pod['volumes']:
            vkey = f'{pod["namespace"]}/{volume_name}'
            if nodes[node]['zone'] not in volumes[vkey]['zones']:
                spec = policy['movable_volumes'][vkey]
                volume_events.append(dict(volume=vkey, action='migrate', zone=nodes[node]['zone'],
                                          detach_minutes=spec['detach_minutes'],
                                          attach_minutes=spec['attach_minutes']))
        moves.append(dict(pod=key, from_node=replica.node, to_node=node,
                          to_zone=nodes[node]['zone'], generation=replacement.generation,
                          ready_at=replacement.ready_at,
                          priority=priority_of(policy['workloads'], pod),
                          latency=policy['zone_latency'].get(nodes[node]['zone'], 0),
                          latency_budget=budget_of(policy['workloads'], pod),
                          volume_events=volume_events))

    tiers = []
    for tier in sorted({priority_of(policy['workloads'], replica.pod)
                        for replica in queued.values()}):
        keys = sorted(key for key, replica in queued.items()
                      if priority_of(policy['workloads'], replica.pod) == tier)
        saved = sorted(key for key in keys if any(move['pod'] == key for move in moves))
        tiers.append(dict(priority=tier, pods=keys, rescued=saved,
                          stranded=sorted(set(keys) - set(saved))))

    return dict(state=state, offline=sorted(offline), moves=moves,
                abandoned=sorted(abandoned, key=lambda row: row['pod']),
                tiers=tiers, candidates=candidates_by_pod, pending=pending(state),
                impacted_count=len(impacted))


def plan_reflow(snapshot, policy, cutover):
    """阶段 B：故障区恢复后的分阶段回迁，全程保持剩余服务可用。"""
    if not policy['assume_recovered']:
        return dict(feasible=False, stages=[], stranded=sorted(move['pod'] for move in cutover['moves']),
                    reason=dict(code='source_zone_still_lost', zone=policy['source_zone']),
                    closure=_closure(snapshot, policy, cutover, None, None))

    nodes = snapshot.by('nodes')
    source_zone = policy['source_zone']
    state = cutover['state']
    state.offline = set()
    capacity = NodeCapacity(nodes, state.replicas.values(), reservations(EMPTY_STRESS))

    exiled = {}
    for key, replica in state.replicas.items():
        origin = _origin_node(snapshot, key)
        if origin and nodes[origin]['zone'] == source_zone \
                and nodes[replica.node]['zone'] != source_zone:
            exiled[key] = replica

    # 回迁从故障区恢复的当下开工：所有切区救回的副本此前已经回暖，
    # 把就绪时刻归一到回迁轴零点，新替身再按暖机时长向后排。
    for key in exiled:
        replica = state.replicas[key]
        state.replicas[key] = Replica(replica.pod, replica.node, 0, replica.generation)
    state.minute = 0

    def reflow_key(item):
        key, replica = item
        pod = replica.pod
        warmup = snapshot.by('workloads')[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        # 高优先级（数字小）先回迁，同优先级暖机短者先走。
        return (priority_of(policy['workloads'], pod), warmup, key)

    ordered = sorted(exiled.items(), key=reflow_key)
    batch = policy['reflow_batch']
    stages = []
    # 回迁轴从零点起算，分钟只随各批暖机完成向前推进。
    minute = state.minute
    index = 0
    workloads = snapshot.by('workloads')
    while index < len(ordered):
        group = ordered[index:index + batch]
        index += batch
        stage_moves = []
        blocked = []
        # 回迁中断期间的预算：本批副本在新替身回暖前不计就绪，剩余服务仍须满足全部预算。
        budgets = emergency_budgets(snapshot, state, [key for key, _ in group])
        violated = [row['budget'] for row in budgets if not row['allowed']]
        if violated:
            # 整批不提交，状态保持不变，由当班人缩批或等待回暖后重试。
            stages.append(dict(index=len(stages) + 1, minute=minute, moves=[],
                               blocked=[dict(pod=key, reason=dict(code='budget', budgets=violated))
                                        for key, _ in group], budgets=budgets,
                               pending=pending(state)))
            break
        for key, replica in group:
            pod = replica.pod
            target_nodes = [node for node in nodes.values() if node['zone'] == source_zone]
            rows = [evaluate(pod, node, snapshot, policy, capacity, state.offline)
                    for node in target_nodes]
            fits = [row for row in rows if row['eligible']]
            if not fits:
                blocked.append(dict(pod=key, current_node=replica.node, reasons=rows[0]['reasons']))
                continue
            chosen = min(fits, key=lambda row: (
                -capacity.available(row['node']).memory,
                -capacity.available(row['node']).cpu, row['node']))
            warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
            replacement = replica.replace_on(chosen['node'], minute, warmup)
            state.replicas[key] = replacement
            capacity.consume(chosen['node'], request(pod))
            stage_moves.append(dict(pod=key, from_node=replica.node, to_node=chosen['node'],
                                    generation=replacement.generation, ready_at=replacement.ready_at,
                                    warmup=warmup))
        stages.append(dict(index=len(stages) + 1, minute=minute, moves=stage_moves,
                           blocked=blocked, budgets=budgets, pending=pending(state)))
        # 回迁不是瞬时完成：推进到本批所有替身回暖，下一批才开工，剩余服务在此期间保持可用。
        if stage_moves:
            minute = max(move['ready_at'] for move in stage_moves)
            state.minute = minute
        if blocked and not stage_moves:
            break

    stranded = sorted(key for key in exiled
                      if nodes[state.replicas[key].node]['zone'] != source_zone)
    if not stranded and exiled:
        state.minute = max(state.minute,
                           max(state.replicas[key].ready_at for key in exiled))
    closure = _closure(snapshot, policy, cutover, state, stranded)
    feasible = not stranded and all(stage['moves'] for stage in stages)
    return dict(feasible=feasible, stages=stages, stranded=stranded,
                reason=None, closure=closure)


def _closure(snapshot, policy, cutover, state, stranded):
    """可安全结束应急状态的最早条件。"""
    conditions = [
        '故障区所有节点恢复可调度',
        '全部已救回副本回到原区并完成回暖就绪',
        '未救回项已有独立处置或确认放弃，不影响在跑服务',
        '应急期间的临时卷迁移已回迁或确认新落区',
    ]
    base = dict(earliest_minute=None,
                rescued_total=len(cutover['moves']),
                stranded_never_rescued=[row['pod'] for row in cutover['abandoned']],
                conditions=conditions)
    if state is None:
        return base | dict(returned_ready=[], still_exiled=sorted(move['pod'] for move in cutover['moves']),
                           warming=[])
    nodes = snapshot.by('nodes')
    source_zone = policy['source_zone']
    rescued = {move['pod'] for move in cutover['moves']}
    returned_ready = sorted(key for key in rescued
                            if state.is_ready(state.replicas[key])
                            and nodes[state.replicas[key].node]['zone'] == source_zone)
    still_exiled = sorted(key for key in rescued
                          if nodes[state.replicas[key].node]['zone'] != source_zone)
    warming = sorted(key for key in rescued
                     if nodes[state.replicas[key].node]['zone'] == source_zone
                     and not state.is_ready(state.replicas[key]))
    earliest = None
    if not still_exiled and not warming and not stranded:
        earliest = max((state.replicas[key].ready_at for key in returned_ready), default=state.minute)
    return base | dict(earliest_minute=earliest, returned_ready=returned_ready,
                       still_exiled=still_exiled, warming=warming)


def simulate(snapshot, policy):
    cutover = plan_cutover(snapshot, policy)
    reflow = plan_reflow(snapshot, policy, cutover)
    rescued = {move['pod'] for move in cutover['moves']}
    if policy['assume_recovered']:
        status = 'reflowed' if reflow['feasible'] else 'reflow_blocked'
    else:
        status = 'degraded' if cutover['abandoned'] else 'protected'
    return dict(
        ruleset='perchcape-failover-1',
        source_zone=policy['source_zone'],
        offline_nodes=cutover['offline'],
        zone_latency=policy['zone_latency'],
        status=status,
        cutover=dict(moves=cutover['moves'], tiers=cutover['tiers'],
                     abandoned=cutover['abandoned'], pending=cutover['pending']),
        reflow=reflow,
        summary=dict(impacted=cutover['impacted_count'], rescued=len(rescued),
                     stranded=len(cutover['abandoned'])),
    )
