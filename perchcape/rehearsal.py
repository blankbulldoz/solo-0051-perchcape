from . import RULESET, scenario, storage
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress, applied=()):
    granted = storage.apply_grants(snapshot, applied)
    state = State.from_snapshot(granted, stress['offline'])
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(granted, state, wave, reserves, applied)
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(granted.data['budgets'], granted.by('workloads'), state, ()))
