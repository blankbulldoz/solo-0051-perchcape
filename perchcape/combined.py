"""Combined release + maintenance rehearsal.

The agreed release moment fixes when release stand-ins are placed. For each
maintenance opening we place the release once at that moment, then evacuate
under the ordinary drain rules, then let both clocks run. A release stand-in
that is placed but not yet ready still occupies its new node; it only counts
toward a budget once its ``ready`` minute is reached. That is where two
actions can each pass their own check and still breach a floor together.

A start is admissible only if the release alone leaves every budget at or
above its floor, every wave passes against the state that already holds the
release stand-ins, and no placement fails. The lowest admissible start at or
after the agreed moment is recommended. Release runs before maintenance, so a
pod named in both lists is rolled once; the state is always re-derived from
the frozen snapshot, so repeated runs agree.
"""
from . import RULESET, scenario
from .availability import check
from .budget_policy import matches
from .fields import obj
from .placement import assign
from .release import conflicts, read as read_release
from .state import State
from .timeline import advance, pending
from .wave import rehearse


def read(raw, snapshot, waves):
    """Read ``release`` (agreed moment plus batches) and optional pressure.

    ``release.at`` is the agreed release moment and the release stand-ins are
    placed there. Every maintenance opening at or after that minute is
    considered, so the answer is the earliest one the combined run survives.
    """
    data = obj(raw, '合跑预演')
    plan = read_release(data.get('release'), snapshot)
    stress = scenario.pressure(data.get('pressure', {}), snapshot)
    return dict(release=plan, waves=waves, pressure=stress)


def simulate(snapshot, gate):
    plan = gate['release']
    waves = gate['waves']
    reserves = scenario.reservations(gate['pressure'])
    base = State.from_snapshot(snapshot, gate['pressure']['offline'])
    release_state, release_moves, blocker = _rollout(snapshot, base, plan, waves, reserves)
    at_release = _clone(base)
    advance(at_release, plan['at'] - at_release.minute)
    release_budgets, lost = _release_budgets(snapshot, at_release, release_state, release_moves)
    common = dict(ruleset=RULESET, agreed=plan['at'], release=plan,
                  conflicts=conflicts(snapshot, plan, waves), release_moves=release_moves,
                  release_budgets=release_budgets, lost=lost, attempts=[])
    if blocker:
        return common | dict(status='blocked', recommended=None,
                             blocker=dict(blocker, stage='release'))
    breached = [row['budget'] for row in release_budgets if not row['allowed']]
    if breached:
        return common | dict(status='blocked', recommended=None,
                             blocker=dict(code='budget', stage='release', budgets=breached))
    attempts = []
    for start in _candidates(plan, waves):
        outcome = _window(snapshot, release_state, waves, reserves, start)
        attempts.append(dict(minute=start, status=outcome['status'], blocker=outcome['blocker']))
        if outcome['status'] == 'completed':
            return common | outcome | dict(status='scheduled', recommended=start, attempts=attempts)
    last = attempts[-1]['blocker'] if attempts else None
    return common | dict(status='blocked', recommended=None, attempts=attempts,
                         blocker=last or dict(code='window', stage='maintenance'))


def _rollout(snapshot, base, plan, waves, reserves):
    """Place every release batch at the agreed moment, in declared order.

    Maintenance targets are closed to release placement even before a wave
    starts: new stand-ins should not be scheduled onto a node already promised
    for evacuation. The closing is transient — it is not written back to the
    returned state — so a blocked wave still reports the node as open.
    """
    state = _clone(base)
    advance(state, plan['at'] - state.minute)
    targets = {node for wave in waves for node in wave['nodes']}
    moves = []
    for batch in plan['batches']:
        moving = {key: state.replicas[key] for key in batch['pods'] if key in state.replicas}
        for key in moving:
            del state.replicas[key]
        branch = _clone(state)
        branch.drained = state.drained | targets
        placed, blocker = assign(snapshot, branch, moving, reserves,
                                 warmup_override=batch['ready'] - state.minute)
        state.replicas = branch.replicas
        if blocker:
            return state, moves, dict(blocker, batch=batch['name'])
        moves.extend(dict(move, batch=batch['name']) for move in placed)
    return state, moves, None


def _release_budgets(snapshot, base, after, moves):
    workloads = snapshot.by('workloads')
    rolled = {move['pod'] for move in moves}
    rows = []
    lost = set()
    for before_row, after_row in zip(check(snapshot.data['budgets'], workloads, base, ()),
                                     check(snapshot.data['budgets'], workloads, after, ())):
        budget = _budget(snapshot, before_row['budget'])
        losses = sorted(key for key in rolled
                        if key in base.replicas and matches(budget, base.replicas[key].pod)
                        and base.is_ready(base.replicas[key]))
        lost.update(losses)
        rows.append(dict(before_row, before=before_row['ready'], after=after_row['ready'],
                         lost=losses, allowed=after_row['ready'] >= before_row['minimum']))
    return rows, sorted(lost)


def _budget(snapshot, name):
    return next(b for b in snapshot.data['budgets'] if f'{b["namespace"]}/{b["name"]}' == name)


def _candidates(plan, waves):
    """Starts at the agreed moment and around every release readiness crossing.

    Only stand-in readiness changes with the opening minute: a wave at minute
    ``s + offset`` sees a stand-in ready exactly when ``s >= ready - offset``.
    The verdict can flip only at those boundaries, so sampling the minute just
    before and at each crossing is enough to find the earliest admissible
    start deterministically.
    """
    offsets = []
    total = 0
    for wave in waves:
        total += wave['wait']
        offsets.append(total)
    starts = {plan['at']}
    for batch in plan['batches']:
        for offset in offsets:
            crossing = batch['ready'] - offset
            starts.add(max(plan['at'], crossing))
            starts.add(max(plan['at'], crossing - 1))
    return sorted(starts)


def _window(snapshot, release_state, waves, reserves, start):
    state = _clone(release_state)
    advance(state, start - state.minute)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            results.append({'index': index, **wave, 'status': 'skipped', 'minute': None})
            continue
        state, result = rehearse(snapshot, state, wave, reserves)
        blocked = result['status'] == 'blocked'
        results.append({'index': index, **result})
    detail = dict(start=start, end_minute=state.minute, drained=sorted(state.drained),
                  pending=pending(state), waves=results,
                  availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
    if blocked:
        failing = next(result for result in results if result['status'] == 'blocked')
        return dict(detail, status='blocked', blocker=failing['blocker'])
    return dict(detail, status='completed', blocker=None)


def _clone(state):
    return State(replicas=dict(state.replicas), offline=set(state.offline),
                 drained=set(state.drained), minute=state.minute)
