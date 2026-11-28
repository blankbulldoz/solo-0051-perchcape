from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def execute(snapshot, waves, stress):
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(snapshot, state, wave, reserves)
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    outcome = dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                   drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                   availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
    return state, outcome


def simulate(snapshot, waves, stress):
    return execute(snapshot, waves, stress)[1]
