from dataclasses import replace

from .availability import check
from .placement import assign
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves, storage_state=None):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    storage_active = storage_state is not None and storage_state.active
    storage_recovery = storage_state.advance(state.minute) if storage_active else []
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None)
    if storage_recovery:
        facts['storage_recovered'] = storage_recovery
    offline = targets & state.offline
    if offline:
        return state, facts | dict(status='blocked',
                                   blocker=dict(code='target_offline', nodes=sorted(offline))), None
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned)), None
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed)), None

    state_token = (state.minute, dict(state.replicas), set(state.drained))
    checkpoint = storage_state.checkpoint() if storage_active else None
    log_marker = len(storage_state.log) if storage_active else 0
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    if storage_active:
        storage_state.release_targets(targets)
    moves, blocker, plan = assign(snapshot, candidate, moving, reserves,
                                  storage_state if storage_active else None, targets)
    if blocker:
        if storage_active:
            storage_state.restore(checkpoint)
        return state, facts | dict(status='blocked', blocker=blocker), None

    waits = []
    if storage_active:
        # 等待期间时钟可能推进，替身基准分钟以最终存储时钟为准。
        candidate.minute = storage_state.minute
        attach_finish = plan['view'].commit()
        waits = plan['waits']
        workloads = snapshot.by('workloads')
        for move in moves:
            pod = moving[move['pod']].pod
            warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
            volume_finish = [attach_finish[f'{pod["namespace"]}/{name}'] for name in pod['volumes']
                             if f'{pod["namespace"]}/{name}' in attach_finish]
            base = max(volume_finish, default=storage_state.minute)
            move['ready_at'] = base + warmup
            candidate.replicas[move['pod']] = replace(candidate.replicas[move['pod']],
                                                       ready_at=move['ready_at'])
        facts['storage_events'] = sorted(storage_state.log[log_marker:],
                                         key=lambda event: (event['minute'], event['volume']))
        facts['waits'] = waits
        facts['exclusive_waits'] = plan['view'].exclusive_waits()
        state.minute = storage_state.minute
    rollback = dict(state=state_token, storage=checkpoint)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate)), rollback
