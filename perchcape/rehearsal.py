from dataclasses import replace

from . import RULESET, scenario, wave
from .availability import check
from .state import State
from .timeline import pending

EXPANSIONS = 20_000


class Exhausted(Exception):
    """The bounded placement search used up its expansion budget."""


def search(snapshot, waves, reserves, initial):
    """Cheapest complete plan across all waves, or None when no plan completes."""
    best = None
    expansions = 0

    def dfs(state, index, cost, chosen):
        nonlocal best, expansions
        if best is not None and cost >= best[0]:
            return
        if index == len(waves):
            best = (cost, chosen)
            return
        facts, blocked, context = wave.screen(snapshot, state, waves[index], reserves)
        if blocked is not None:
            return
        for placement in wave.arrange(context):
            expansions += 1
            if expansions > EXPANSIONS:
                raise Exhausted
            if best is not None and cost + placement[0] >= best[0]:
                continue
            step, follow, result = wave.commit(facts, context, placement)
            dfs(follow, index + 1, cost + step, chosen + [(follow, result)])

    try:
        dfs(initial, 0, 0, [])
    except Exhausted:
        pass
    return best[1] if best is not None else None


def greedy(snapshot, waves, reserves, initial):
    """Commit each wave's cheapest placement, stopping at the first blocked wave."""
    state = initial
    results = []
    blocked = False
    for spec in waves:
        if blocked:
            results.append((state, spec | {'status': 'skipped', 'minute': None}))
            continue
        facts, blocker, context = wave.screen(snapshot, state, spec, reserves)
        if blocker is None:
            placement = next(wave.arrange(context), None)
            if placement is not None:
                _, state, result = wave.commit(facts, context, placement)
                results.append((state, result))
                continue
            attempted, pod, rows = context[2].diagnose()
            blocker = dict(status='blocked', blocker=dict(code='no_placement', pod=pod,
                                                          candidates=rows, attempted=attempted))
        state = replace(state, minute=state.minute + spec['wait'])
        results.append((state, facts | blocker))
        blocked = True
    return results


def simulate(snapshot, waves, stress):
    reserves = scenario.reservations(stress)
    initial = State.from_snapshot(snapshot, stress['offline'])
    trace = search(snapshot, waves, reserves, initial)
    if trace is None:
        trace = greedy(snapshot, waves, reserves, initial)
    final = trace[-1][0]
    results = [dict(index=index) | result for index, (_, result) in enumerate(trace, start=1)]
    moves = [move for _, result in trace for move in result.get('moves', [])]
    satisfied = sum(1 for move in moves if move.get('preference', {}).get('matched'))
    sacrificed = sum(1 for move in moves if 'preference' in move and not move['preference']['matched'])
    return dict(ruleset=RULESET,
                status='blocked' if any(result['status'] == 'blocked' for result in results) else 'completed',
                waves=results, drained=sorted(final.drained), end_minute=final.minute,
                pending=pending(final),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), final, ()),
                placement=dict(moves=len(moves), satisfied=satisfied, sacrificed=sacrificed))
