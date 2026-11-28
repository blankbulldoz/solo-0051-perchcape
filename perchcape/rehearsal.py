from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, plan, stress):
    schedule = dict(origin=plan['origin'], windows=plan['windows'])
    state = State.from_snapshot(snapshot, stress['offline'], schedule)
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    cursor = 0
    for index, wave in enumerate(plan['waves'], start=1):
        if blocked:
            result = wave | dict(status='skipped', minute=None, clock=None, start_at=wave['start_at'],
                                 recovered=[], moves=[], retained=[], budgets=[], blocker=None,
                                 open_windows=[], workable=None)
        else:
            start = scenario.resolve_start(cursor, wave)
            state, result = rehearse(snapshot, state, wave, reserves, start)
            cursor = state.minute
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    return dict(ruleset=RULESET, schedule=schedule, status='blocked' if blocked else 'completed',
                waves=results, drained=sorted(state.drained), end_minute=state.minute,
                end_clock=state.wall_clock(state.minute),
                pending=pending(state), availability=check(
                    snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
