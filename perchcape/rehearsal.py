from . import RULESET, scenario
from .availability import check
from .scale import ScaleState
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress, scale_plan=None):
    scale = None
    scale_events = []
    if scale_plan is not None:
        scale = ScaleState.start(snapshot.by('workloads'), scale_plan)
        scale_events = scale.apply_steps()
    state = State.from_snapshot(snapshot, stress['offline'], scale)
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
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                scale_events=scale_events,
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
