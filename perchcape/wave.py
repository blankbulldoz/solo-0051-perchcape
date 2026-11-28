from dataclasses import dataclass

from .availability import check
from .placement import assign
from .timeline import advance, pending


@dataclass(frozen=True)
class Attempt:
    """The outcome of evaluating one wave against one starting state.

    ``committed`` is the state the plan may continue from: the elapsed wait and
    any warm-ups are kept even when the wave is blocked, but no part of a blocked
    wave's proposed placement is committed. ``facts`` is the archived wave record.
    ``trial`` is the intermediate view: the state after waiting, every candidate
    row considered, and proposed moves that were not committed. Neither the
    starting state nor its replicas are modified.
    """

    committed: object
    facts: dict
    trial: dict


def evaluate(snapshot, state, wave, reserves):
    """Evaluate a single wave without mutating ``state`` or the snapshot."""
    targets = set(wave['nodes'])
    current, recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=current.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None)
    trial = dict(minute=current.minute, recovered=recovery, state=current.snapshot(), targets=sorted(targets),
                 stage='wait', committed=False, moving=[], retained=[], budgets=[], blocked=None,
                 placements=[], proposed=[], moves=[])

    def blocked(facts, blocker, stage):
        trial.update(stage=stage, blocked=blocker, budgets=facts['budgets'], retained=facts['retained'])
        return Attempt(current, facts | dict(status='blocked', blocker=blocker), trial)

    offline = targets & current.offline
    if offline:
        return blocked(facts, dict(code='target_offline', nodes=sorted(offline)), 'offline')

    occupants = {key: replica for key, replica in current.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return blocked(facts, dict(code='pinned_pod', pods=pinned), 'pinned')

    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    trial.update(moving=sorted(moving), retained=facts['retained'])
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), current, moving)
    trial['budgets'] = facts['budgets']
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return blocked(facts, dict(code='budget', budgets=failed), 'budget')

    candidate = current.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker, placements = assign(snapshot, candidate, moving, reserves)
    trial['placements'] = placements
    if blocker:
        trial['proposed'] = list(blocker.get('attempted', []))
        return blocked(facts, blocker, 'placement')

    trial.update(stage='committed', committed=True, moves=moves)
    return Attempt(candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate)), trial)
