from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request

PERMANENT_STORAGE = {'driver_unavailable', 'volume_zone'}
TEMPORARY_STORAGE = {'mount_slots', 'exclusive_detach'}


def assign(snapshot, branch, moving, reserves, storage_state=None, targets=frozenset()):
    """逐个放置整波副本。

    存储模型启用时，槽位/独占卷等待会让时钟推进到下一存储事件后整波重试；
    永久原因（驱动不可用等）直接阻断。返回 (moves, blocker, plan)。
    """
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    workloads = snapshot.by('workloads')
    node_capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)

    if storage_state is None or not storage_state.active:
        moves, blocker = _greedy(snapshot, branch, moving, reserves, node_capacity,
                                 volumes, workloads, nodes, None)
        return moves, blocker, None

    waits = []
    while True:
        view = storage_state.view(targets)
        moves, blocker = _greedy(snapshot, branch, moving, reserves, node_capacity,
                                 volumes, workloads, nodes, view)
        if blocker is None:
            return moves, None, dict(view=view, waits=waits)
        reason_codes, temporary_hits, permanent_hits = _classify(blocker)
        if not temporary_hits:
            if permanent_hits:
                blocker['code'] = 'no_mount_point'
            return [], blocker, None
        # 仅当确有在途存储作业会改变现状时才等待；否则等待类原因实际无法解除。
        event_minute = storage_state.next_event_minute()
        if event_minute is None or event_minute <= storage_state.minute:
            blocker['code'] = 'no_mount_point'
            return [], blocker, None
        waits.append(dict(minute=storage_state.minute, until=event_minute,
                          pod=blocker['pod'], reasons=sorted(temporary_hits)))
        storage_state.advance(event_minute)
        node_capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)
        # 推进后若临时原因仍未解除且没有更多事件，判定永久无挂载点。
        if storage_state.next_event_minute() is None:
            view2 = storage_state.view(targets)
            _moves, blocker2 = _greedy(snapshot, branch, moving, reserves, node_capacity,
                                       volumes, workloads, nodes, view2)
            if blocker2 is not None:
                _codes, temp2, _perm = _classify(blocker2)
                if not temp2:
                    blocker2['code'] = 'no_mount_point' if _perm else blocker2['code']
                    return [], blocker2, None


def _classify(blocker):
    reason_codes = set()
    temporary_hits = set()
    permanent_hits = set()
    for row in blocker['candidates']:
        for reason in row['reasons']:
            code = reason['code']
            reason_codes.add(code)
            if code in TEMPORARY_STORAGE and reason.get('temporary', True):
                temporary_hits.add(code)
            elif code in PERMANENT_STORAGE:
                permanent_hits.add(code)
    return reason_codes, temporary_hits, permanent_hits


def _greedy(snapshot, branch, moving, reserves, node_capacity, volumes, workloads, nodes, view):
    def options(replica):
        rows = [evaluate(replica.pod, node, branch, volumes, node_capacity) for node in nodes.values()]
        if view is not None:
            for row in rows:
                eligible, _temporary, storage_reasons = view.evaluate(replica.pod, nodes[row['node']])
                row['reasons'].extend(storage_reasons)
                row['eligible'] = row['eligible'] and eligible
        return rows

    # 约束最多的副本先放，其次是请求最大的副本。
    def order(item):
        key, replica = item
        need = request(replica.pod)
        return (sum(row['eligible'] for row in options(replica)), -need.memory, -need.cpu, key)

    moves = []
    for key, replica in sorted(moving.items(), key=order):
        rows = options(replica)
        fits = [row['node'] for row in rows if row['eligible']]
        if not fits:
            return [], dict(code='no_placement', pod=key, candidates=rows, attempted=moves)

        def preference(name):
            free = node_capacity.available(name)
            base = (free.memory, free.cpu, free.slots, name)
            if view is None:
                return base
            driver_slots = tuple(sorted(
                (driver, limit - len(view._driver_volumes(name, driver)))
                for driver, limit in nodes[name].get('mount_limits', {}).items()))
            return (free.memory, free.cpu, free.slots, driver_slots, name)

        node = min(fits, key=preference)
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        replacement = replica.replace_on(node, branch.minute, warmup)
        branch.replicas[key] = replacement
        node_capacity.consume(node, request(pod))
        if view is not None:
            view.stage(pod, node)
        moves.append(dict(pod=key, from_node=replica.node, to_node=node, generation=replacement.generation,
                          ready_at=replacement.ready_at))
    return moves, None
