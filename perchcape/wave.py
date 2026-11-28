from .availability import check
from .placement import assign
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves, search, hints):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None, search=None)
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
    wave_hints = {key: node for key, node in hints.items() if key in moving}
    moves, blocker, report = assign(snapshot, candidate, moving, reserves,
                                    search['deadline_seconds'], wave_hints)
    if blocker:
        # The candidate branch is discarded entirely: no partial placement is committed.
        # Only verdict flags enter the evidence; search counters and timing vary with
        # ambient history and are exposed separately at runtime.
        deterministic = dict(blocker)
        deterministic.pop('timing', None)
        deterministic.pop('hints', None)
        if 'search' in deterministic:
            stats = deterministic['search']
            deterministic['search'] = {key: stats[key] for key in
                                       ('engine', 'deadline_seconds', 'exhausted', 'timed_out')
                                       if key in stats}
        facts['blocker'] = deterministic
        if report is not None:
            facts['search'] = dict(search=_verdict(report['search']))
        return state, facts | dict(status='blocked')
    if report is not None:
        facts['search'] = dict(search=_verdict(report['search']))
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))


def _verdict(stats):
    return {key: stats[key] for key in
            ('engine', 'deadline_seconds', 'exhausted', 'timed_out') if key in stats}
