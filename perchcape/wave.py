from .availability import check
from .borrowing import attempt_borrow
from .placement import assign
from .timeline import advance, pending

EMPTY_BORROW = dict(status='not_needed', reclaimed=[], lost_ready=[],
                    freed=dict(by_node={}, total=dict(cpu=0, memory=0, slots=0)),
                    caps=[], free_after=[], attempts=[])


def rehearse(snapshot, state, wave, reserves, borrow):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None, borrowing=dict(EMPTY_BORROW))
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
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves)
    if blocker is None:
        return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))
    if borrow is None:
        return state, facts | dict(status='blocked', blocker=blocker)
    borrowed, borrowed_moves, borrow_facts = attempt_borrow(
        snapshot, candidate, moving, reserves, borrow, blocker)
    if borrowed is None:
        return state, facts | dict(status='blocked', blocker=dict(
            code='no_borrow_plan', pod=blocker.get('pod'), attempts=borrow_facts['attempts'],
            candidates=blocker.get('candidates')))
    return borrowed, facts | dict(status='completed', moves=borrowed_moves,
                                  pending=pending(borrowed), borrowing=borrow_facts)
