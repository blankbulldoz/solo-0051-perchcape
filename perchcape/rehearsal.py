from dataclasses import dataclass

from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import evaluate


@dataclass(frozen=True)
class Walk:
    """A plan replayed through the shared single-wave boundary."""

    steps: list
    result: dict
    final_state: State


def initial_state(snapshot, stress):
    return State.from_snapshot(snapshot, stress['offline'])


def skipped(index, wave, state):
    facts = {'index': index, **wave, 'status': 'skipped', 'minute': None}
    trial = dict(minute=None, targets=wave['nodes'], wait=wave['wait'], status='skipped',
                 stage='skipped', committed=False, recovered=[], moving=[], retained=[],
                 budgets=[], placements=[], proposed=[], blocked=None, moves=[],
                 state=state.snapshot())
    return dict(index=index, start=state.snapshot(), facts=facts, trial=trial,
                next=state.snapshot())


def walk(snapshot, waves, stress, start=None):
    """Evaluate every wave, exposing each attempt's trial state and continuation point.

    A blocked wave leaves no proposed placement behind: the next checkpoint keeps
    the elapsed wait and warm-ups only. Later waves are skipped without touching it.
    """
    state = start if start is not None else initial_state(snapshot, stress)
    reserves = scenario.reservations(stress)
    steps = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            steps.append(skipped(index, wave, state))
            continue
        attempt = evaluate(snapshot, state, wave, reserves)
        steps.append(dict(index=index, start=state.snapshot(), facts=attempt.facts,
                          trial=attempt.trial, next=attempt.committed.snapshot()))
        state = attempt.committed
        blocked = attempt.facts['status'] == 'blocked'
    result = dict(ruleset=RULESET, status='blocked' if blocked else 'completed',
                  waves=[{'index': step['index']} | step['facts'] for step in steps],
                  drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                  availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
    return Walk(steps, result, state)


def simulate(snapshot, waves, stress, start=None):
    return walk(snapshot, waves, stress, start).result
