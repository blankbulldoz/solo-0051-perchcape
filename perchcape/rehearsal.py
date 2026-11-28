from . import RULESET, pathways, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress):
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    timeline = [dict(minute=0, wave=0, paths=pathways.evaluate(snapshot, state))]
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(snapshot, state, wave, reserves)
            blocked = result['status'] == 'blocked'
            for event in result.get('path_events', []):
                timeline.append(dict(minute=event['minute'], wave=index, paths=event['paths']))
            if 'paths' in result:
                timeline.append(dict(minute=state.minute, wave=index, paths=result['paths']))
        results.append({'index': index} | result)
    trace = pathways.compress(timeline)
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()),
                paths=dict(baseline=timeline[0]['paths'], trace=trace, summary=pathways.summarize(timeline)))
