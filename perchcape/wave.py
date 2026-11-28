from . import zones
from .availability import check
from .placement import assign
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None)
    offline = targets & state.offline
    if offline:
        return state, facts | dict(status='blocked', blocker=dict(code='target_offline', nodes=sorted(offline)))
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned))
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    nodes = snapshot.by('nodes')
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving, nodes)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        zones.failures(snapshot, state, targets, moving, reserves, facts['budgets'], nodes)
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed))
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves)
    if blocker:
        return state, facts | dict(status='blocked', blocker=blocker)
    if zones.enabled(snapshot.data['budgets']):
        zones.landings(snapshot.data['budgets'], facts['budgets'], candidate.replicas, moves, nodes)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))
