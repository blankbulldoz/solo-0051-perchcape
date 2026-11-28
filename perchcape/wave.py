from . import storage
from .availability import check
from .placement import assign, prepare
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves, applied=()):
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
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed))
    candidate = prepare(state, targets, moving)
    moves, blocker = assign(snapshot, candidate, moving, reserves)
    if blocker:
        if applied:
            blocker['applied'] = [dict(value) for value in applied]
        advice = storage.advise(snapshot, state, targets, moving, reserves, applied, blocker['pod'],
                                blocker['candidates'])
        if advice:
            blocker['storage'] = advice
        return state, facts | dict(status='blocked', blocker=blocker)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))
