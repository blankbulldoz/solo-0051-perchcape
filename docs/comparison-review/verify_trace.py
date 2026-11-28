#!/usr/bin/env python3
"""Check that protocol.course_trace is an exact projection, not a sampling.

The claim in review.md is that the readiness course is piecewise constant and
therefore exactly representable at the finitely many minutes where a replica's
`ready_at` is crossed or a wave commits.  This script checks that against
production `simulate` over a fixed, seeded grid of plan/fixture combinations:

  * the last trace row at `end_minute` equals the record's endpoint budgets;
  * every minute a moved replica becomes ready has a trace row.

    python3 -I docs/comparison-review/verify_trace.py
"""
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import protocol as pr  # noqa: E402

from check_claims import ONE, P1, P2, P3, W8, load, simulate  # noqa: E402

NAMES = ('gull-ink', 'gull-sand', 'tern-reed', 'heron-shale', 'tern-flint', 'rail-mist')
PLANS = (ONE, P1, P2, P3, W8)


def row_at(trace, minute):
    visible = [row for row in trace if row['minute'] <= minute]
    return max(visible, key=lambda row: (row['minute'], pr._order(row['event']), row['event']))


def endpoint(trace, minute):
    return [(b['budget'], b['ready'], b['minimum'], b['ready'] - b['minimum'])
            for b in row_at(trace, minute)['budgets']]


def main():
    fixtures = {name: load(name) for name in
                ('base', 'A-rebuild', 'B-zone', 'C-warmup', 'D-rule', 'E-relabel', 'F-inert', 'G-absolute')}
    random.seed(11)
    checked = mismatches = missing = 0
    for _ in range(120):
        snapshot = random.choice(list(fixtures.values()))
        if random.random() < 0.5:
            plan = [{'nodes': [target], 'wait': random.randint(0, 6)}
                    for target in random.sample(NAMES, random.randint(1, 3))]
        else:
            plan = random.choice(PLANS)
        trace = pr.course_trace(snapshot, plan)
        result = simulate(snapshot, plan)
        want = [(b['budget'], b['ready'], b['minimum'], b['ready'] - b['minimum'])
                for b in result['availability']]
        checked += 1
        if endpoint(trace, result['end_minute']) != want:
            mismatches += 1
        minutes = {row['minute'] for row in trace}
        needed = ({move['ready_at'] for wave in result['waves'] for move in wave.get('moves', [])}
                  | {event['minute'] for wave in result['waves'] for event in wave.get('recovered', [])}
                  | {item['minute'] for item in result['pending']})
        if any(minute <= result['end_minute'] and minute not in minutes for minute in needed):
            missing += 1
    print(f'plans checked: {checked}, endpoint mismatches: {mismatches}, missing ready minutes: {missing}')
    if mismatches or missing:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
