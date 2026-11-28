from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress, trace=None):
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            placements = []
            state, result = rehearse(snapshot, state, wave, reserves, placements)
            if trace is not None:
                trace.setdefault('waves', []).append(
                    dict(index=index, status=result['status'], minute=result['minute'],
                         wait=result['wait'], blocker=(result['blocker'] or {}).get('code'),
                         budgets=result['budgets']))
                trace.setdefault('placements', []).extend(dict(entry, wave=index) for entry in placements)
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
