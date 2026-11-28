from .availability import check
from .placement import assign
from .timeline import advance, pending


def drain(snapshot, state, targets, reserves, warmup=None):
    """Try to evacuate every managed replica on ``targets`` at ``state.minute``.

    Returns ``(branch, facts)``. ``facts`` never mutates ``state``; the caller
    keeps the branch only when ``facts['blocker']`` is ``None``. ``warmup``
    overrides the workload warm-up for this move (release stand-ins carry their
    own readiness clock).
    """
    targets = set(targets)
    facts = dict(moves=[], retained=[], budgets=[], blocker=None)
    offline = targets & state.offline
    if offline:
        return state, facts | dict(blocker=dict(code='target_offline', nodes=sorted(offline)))
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(blocker=dict(code='pinned_pod', pods=pinned))
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(blocker=dict(code='budget', budgets=failed))
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves, warmup)
    if blocker:
        return state, facts | dict(blocker=blocker)
    return candidate, facts | dict(moves=moves, pending=pending(candidate))


def rehearse(snapshot, state, wave, reserves):
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery)
    branch, outcome = drain(snapshot, state, wave['nodes'], reserves)
    facts.update(outcome)
    if outcome['blocker']:
        return state, facts | dict(status='blocked')
    return branch, facts | dict(status='completed')
