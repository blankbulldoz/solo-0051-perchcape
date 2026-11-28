from dataclasses import replace

from .availability import check
from .placement import Planner
from .timeline import pending, recovered


def screen(snapshot, state, wave, reserves):
    """Advance the clock and apply the placement-independent checks of one wave."""
    targets = set(wave['nodes'])
    minute = state.minute + wave['wait']
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=minute,
                 recovered=recovered(state, wave['wait']), moves=[], retained=[], budgets=[], blocker=None)
    state = replace(state, minute=minute)
    offline = targets & state.offline
    if offline:
        return facts, dict(status='blocked', blocker=dict(code='target_offline', nodes=sorted(offline))), None
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return facts, dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned)), None
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return facts, dict(status='blocked', blocker=dict(code='budget', budgets=failed)), None
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    return facts, None, (candidate, moving, Planner(snapshot, candidate, moving, reserves))


def arrange(context):
    """All placements of one wave, cheapest sacrifice first."""
    return context[2].placements()


def commit(facts, context, placement):
    """Apply one placement alternative to a fresh state and build the wave record."""
    candidate, moving, planner = context
    cost, decisions, headroom = placement
    state = candidate.fork()
    moves = []
    for key, name, score, tied in decisions:
        replica = moving[key]
        pod = replica.pod
        workload = planner.workloads[f'{pod["namespace"]}/{pod["owner"]}']
        replacement = replica.replace_on(name, state.minute, workload['warmup'])
        state.replicas[key] = replacement
        move = dict(pod=key, from_node=replica.node, to_node=name, generation=replacement.generation,
                    ready_at=replacement.ready_at, choice=dict(score=score, tied=tied))
        preferred = workload.get('zone')
        if preferred is not None:
            move['preference'] = dict(zone=preferred, matched=planner.nodes[name]['zone'] == preferred)
        moves.append(move)
    return cost, state, facts | dict(status='completed', moves=moves, pending=pending(state),
                                     headroom=headroom)
