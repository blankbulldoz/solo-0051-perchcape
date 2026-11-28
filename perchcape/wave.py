from . import pathways
from .availability import check
from .placement import assign
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None, path_events=[])
    if recovery and snapshot.data['paths']:
        facts['path_events'] = [dict(minute=event['minute'], paths=pathways.evaluate(snapshot, state, event['minute']))
                                for event in recovery]
    offline = targets & state.offline
    if offline:
        return state, facts | dict(status='blocked', blocker=dict(code='target_offline', nodes=sorted(offline)),
                                   paths=pathways.evaluate(snapshot, state))
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned),
                                   paths=pathways.evaluate(snapshot, state))
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed),
                                   paths=pathways.evaluate(snapshot, state))
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves)
    if blocker:
        return state, facts | dict(status='blocked', blocker=blocker,
                                   paths=pathways.evaluate(snapshot, state))
    facts['paths'] = pathways.evaluate(snapshot, candidate)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))
