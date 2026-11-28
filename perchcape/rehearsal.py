from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress, search, hints=None):
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    hints = hints or {}
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(snapshot, state, wave, reserves, search, hints)
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))


def probe(snapshot, waves, stress, search, hints=None):
    """Run the same plan without archiving, keeping volatile search counters and timing."""
    from .placement import assign

    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    hints = hints or {}
    diagnostics = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            diagnostics.append({'index': index, 'status': 'skipped'})
            continue
        targets = set(wave['nodes'])
        occupants = {key: replica for key, replica in state.replicas.items()
                     if replica.node in targets}
        moving = {key: replica for key, replica in occupants.items()
                  if replica.pod['mode'] == 'managed'}
        candidate = state.branch(targets)
        for key in moving:
            del candidate.replicas[key]
        wave_hints = {key: node for key, node in hints.items() if key in moving}
        _, blocker, report = assign(snapshot, candidate, moving, reserves,
                                    search['deadline_seconds'], wave_hints)
        if report is not None:
            diagnostics.append({'index': index, **report})
        blocked = blocked or blocker is not None
    return dict(ruleset=RULESET, search=search, diagnostics=diagnostics)
