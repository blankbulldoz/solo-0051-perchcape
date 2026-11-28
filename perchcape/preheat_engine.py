"""含镜像拉取的逐波回暖与预热安排引擎。

复用 candidates/capacity/timeline/availability 的核算口径，只在替身落位处
增加层复用与区级拉取队列，使就绪时间同时反映暖机与镜像准备。
就绪分钟向上取整：不足一分钟的拉取也按一分钟计入，避免提前满足预算。
"""
import math

from .availability import check
from .candidates import evaluate
from .capacity import NodeCapacity
from .errors import PullBlockedError
from .pods import request
from .preheat import ImageReplica, ImageState
from .scenario import reservations
from .timeline import advance, pending


def _assign_with_pulls(snapshot, state, moving, size_of, pull_log, start_minute):
    """与 placement.assign 相同的确定性排序，额外把拉取完成时间计入就绪。"""
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    workloads = snapshot.by('workloads')
    capacity = NodeCapacity(nodes, state.replicas.values(), state.reserves)

    def options(replica):
        return [evaluate(replica.pod, node, state, volumes, capacity) for node in nodes.values()]

    def order(item):
        key, replica = item
        need = request(replica.pod)
        return (sum(row['eligible'] for row in options(replica)), -need.memory, -need.cpu, key)

    moves = []
    for key, replica in sorted(moving.items(), key=order):
        fits = [row['node'] for row in options(replica) if row['eligible']]
        if not fits:
            return [], dict(code='no_placement', pod=key,
                            candidates=options(replica), attempted=moves)
        def preference(name):
            free = capacity.available(name)
            return (free.memory, free.cpu, free.slots, name)

        node = min(fits, key=preference)
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        # 无论是否预热都要核算镜像准备；预热只改变层来自本区缓存还是跨区拉取。
        if replica.image:
            try:
                pull_done = state.pull(replica.image, node, start_minute, size_of, pull_log)
            except PullBlockedError as exc:
                return [], dict(code=exc.detail['code'], pod=key, node=node,
                                image=replica.image, zone=exc.detail['zone'],
                                layers=exc.detail['layers'])
            ready_at = math.ceil(max(start_minute, pull_done)) + warmup
        else:
            ready_at = start_minute + warmup
        replacement = ImageReplica(pod, node, ready_at, replica.generation + 1, replica.image)
        state.replicas[key] = replacement
        capacity.consume(node, request(pod))
        moves.append(dict(pod=key, from_node=replica.node, to_node=node,
                          generation=replacement.generation, ready_at=replacement.ready_at,
                          image=replica.image))
    return moves, None


def run(snapshot, waves, stress, facts, size_of, preloaded=None):
    """逐波模拟镜像拉取与回暖。

    preloaded 为预热结束后各节点持有的层集合；为 None 时沿用快照原始缓存，
    即不预热基线。无论是否预热，每个替身都要核算镜像准备，预热只改变层的来源
    （本节点/区内缓存，或跨区拉取）。
    """
    state = ImageState.from_snapshot(snapshot, stress['offline'], facts)
    if preloaded is not None:
        for node, layers in preloaded.items():
            state.node_layers[node] = set(layers)
    state.reserves = reservations(stress)
    pull_log = []
    blocked = False
    results = []
    for index, wave in enumerate(waves, start=1):
        base = {'index': index, 'nodes': wave['nodes'], 'wait': wave['wait'],
                'minute': state.minute, 'recovered': [], 'moves': [], 'retained': [],
                'budgets': [], 'blocker': None}
        if blocked:
            results.append(base | {'status': 'skipped', 'minute': None, 'recovered': []})
            continue
        base['recovered'] = advance(state, wave['wait'])
        targets = set(wave['nodes'])
        if targets & state.offline:
            blocked = True
            results.append(base | {'status': 'blocked',
                                   'blocker': dict(code='target_offline',
                                                   nodes=sorted(targets & state.offline))})
            continue
        occupants = {key: r for key, r in state.replicas.items() if r.node in targets}
        pinned = sorted(key for key, r in occupants.items() if r.pod['mode'] == 'pinned')
        if pinned:
            blocked = True
            results.append(base | {'status': 'blocked',
                                   'blocker': dict(code='pinned_pod', pods=pinned)})
            continue
        moving = {key: r for key, r in occupants.items() if r.pod['mode'] == 'managed'}
        base['retained'] = sorted(set(occupants) - moving.keys())
        base['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
        failed = [row['budget'] for row in base['budgets'] if not row['allowed']]
        if failed:
            blocked = True
            results.append(base | {'status': 'blocked',
                                   'blocker': dict(code='budget', budgets=failed)})
            continue
        branch = state.branch(targets)
        branch.reserves = state.reserves
        for key in moving:
            del branch.replicas[key]
        moves, blocker = _assign_with_pulls(snapshot, branch, moving, size_of, pull_log,
                                            state.minute)
        if blocker:
            blocked = True
            results.append(base | {'status': 'blocked', 'blocker': blocker})
            continue
        state = branch
        results.append(base | {'status': 'completed', 'moves': moves, 'pending': pending(state)})
    return dict(status='blocked' if blocked else 'completed', waves=results,
                end_minute=state.minute, drained=sorted(state.drained), pull_log=pull_log,
                cross_bytes=state.pipes.cross_bytes, local_bytes=state.pipes.local_bytes,
                cross_by_zone=dict(state.pipes.cross_by_zone),
                local_by_zone=dict(state.pipes.local_by_zone), state=state)
