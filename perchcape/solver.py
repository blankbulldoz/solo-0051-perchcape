"""Whole-wave placement: the legacy greedy pass and a time-bounded backtracking search.

The greedy pass reproduces the historical perchcape-1 ordering exactly, so rehearsals
that already complete keep their proven placement unchanged. When it fails, a
deterministic depth-first search reconsiders earlier pods until it either finds a
complete atomic placement, proves the wave infeasible, or runs past the search deadline.
"""
import time

from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


def _rows_for(replica, nodes, branch, volumes, capacity):
    return [evaluate(replica.pod, node, branch, volumes, capacity) for node in nodes.values()]


def _option_count(replica, nodes, branch, volumes, capacity):
    return sum(row['eligible'] for row in _rows_for(replica, nodes, branch, volumes, capacity))


def _ordered(moving, nodes, branch, volumes, capacity):
    """Most constrained first, then the largest memory/CPU request, then stable name."""
    def order(item):
        key, replica = item
        need = request(replica.pod)
        return (_option_count(replica, nodes, branch, volumes, capacity),
                -need.memory, -need.cpu, key)

    return sorted(moving.items(), key=order)


def _node_preference(capacity, name):
    free = capacity.available(name)
    return (free.memory, free.cpu, free.slots, name)


def _build_moves(snapshot, branch, moving, chosen, minute):
    workloads = snapshot.by('workloads')
    moves = []
    for key, node in chosen.items():
        replica = moving[key]
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        replacement = replica.replace_on(node, minute, warmup)
        branch.replicas[key] = replacement
        moves.append(dict(pod=key, from_node=replica.node, to_node=node,
                          generation=replacement.generation, ready_at=replacement.ready_at))
    return sorted(moves, key=lambda move: move['pod'])


def greedy(snapshot, branch, moving, reserves):
    """The historical deterministic one-by-one placement; no backtracking."""
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)
    chosen = {}
    attempted = []
    for key, replica in _ordered(moving, nodes, branch, volumes, capacity):
        rows = _rows_for(replica, nodes, branch, volumes, capacity)
        fits = [row['node'] for row in rows if row['eligible']]
        if not fits:
            return [], dict(code='no_placement', pod=key, candidates=rows,
                            attempted=attempted, search=dict(engine='greedy'))
        node = min(fits, key=lambda name: _node_preference(capacity, name))
        capacity.consume(node, request(replica.pod))
        chosen[key] = node
        attempted.append(key)
    moves = _build_moves(snapshot, branch, moving, chosen, branch.minute)
    return moves, None


def search(snapshot, branch, moving, reserves, deadline_seconds, hints=None):
    """Greedy first, then time-bounded backtracking over the whole wave."""
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)
    ordered = _ordered(moving, nodes, branch, volumes, capacity)
    keys = [key for key, _ in ordered]
    hints = hints or {}
    started = time.monotonic()
    deadline = started + deadline_seconds

    static = {}
    for key, replica in ordered:
        rows = _rows_for(replica, nodes, branch, volumes, capacity)
        static[key] = {row['node']: row['eligible'] for row in rows}

    chosen = {}
    stats = dict(engine='backtracking', nodes=0, backtracks=0,
                 deadline_seconds=deadline_seconds,
                 exhausted=False, timed_out=False)
    hint_outcome = _plan_hints(keys, static, hints)

    def dynamic_fits(index):
        key = keys[index]
        replica = moving[key]
        need = request(replica.pod)
        result = []
        for name, eligible in static[key].items():
            if eligible and not capacity.available(name).missing(need):
                result.append(name)
        return sorted(result, key=lambda name: _node_preference(capacity, name))

    def forward_check(index):
        # A pod placed later must still have at least one node with room left.
        for later in range(index + 1, len(keys)):
            if not dynamic_fits(later):
                return False
        return True

    def dfs(index):
        if index == len(keys):
            return True
        stats['nodes'] += 1
        if stats['nodes'] % 256 == 0 and time.monotonic() >= deadline:
            stats['timed_out'] = True
            return False
        key = keys[index]
        replica = moving[key]
        preferred = hint_outcome['preferred'].get(key)
        candidates = dynamic_fits(index)
        if preferred is not None and preferred in candidates:
            candidates = [preferred] + [name for name in candidates if name != preferred]
        for node in candidates:
            chosen[key] = node
            capacity.consume(node, request(replica.pod))
            if forward_check(index) and dfs(index + 1):
                return True
            capacity.release(node, request(replica.pod))
            del chosen[key]
            stats['backtracks'] += 1
        return False

    complete = dfs(0)
    elapsed = round(time.monotonic() - started, 6)
    # Deterministic counters live in stats; wall-clock timing is separate so archived
    # evidence stays byte-identical across repeated runs of the same request.
    stats.pop('elapsed_seconds', None)
    timing = dict(elapsed_seconds=elapsed)
    if complete:
        stats['exhausted'] = False
        moves = _build_moves(snapshot, branch, moving, chosen, branch.minute)
        return moves, None, dict(search=stats, timing=timing, hints=hint_outcome['report'],
                                 history=_history(hint_outcome, chosen))

    # No branch on the current path can be applied: the wave stays uncommitted.
    failure_key = next((key for key in keys if key not in chosen), keys[-1])
    rows = _rows_for(moving[failure_key], nodes, branch, volumes, capacity)
    if stats['timed_out']:
        stats['exhausted'] = False
        code = 'search_timeout'
    else:
        stats['exhausted'] = True
        code = 'search_exhausted'
    blocker = dict(code=code, pod=failure_key, candidates=rows,
                   attempted=sorted(chosen), search=stats, timing=timing,
                   hints=hint_outcome['report'])
    return [], blocker, dict(search=stats, timing=timing, hints=hint_outcome['report'],
                             history=_history(hint_outcome, chosen))


def _plan_hints(keys, static, hints):
    preferred = {}
    report = []
    for key in keys:
        hinted = hints.get(key)
        if hinted is None:
            continue
        if hinted in static[key] and static[key][hinted]:
            preferred[key] = hinted
            report.append(dict(pod=key, node=hinted, status='reused'))
        else:
            reason = 'unknown_node' if hinted not in static[key] else 'not_eligible'
            report.append(dict(pod=key, node=hinted, status='rejected', reason=reason))
    return dict(preferred=preferred, report=report)


def _history(hint_outcome, chosen):
    reused = sorted(row['pod'] for row in hint_outcome['report']
                    if row['status'] == 'reused' and chosen.get(row['pod']) == row['node'])
    changed = sorted(row['pod'] for row in hint_outcome['report']
                     if row['status'] == 'reused' and chosen.get(row['pod']) != row['node'])
    return dict(reused=reused, changed=changed)
