#!/usr/bin/env python3
"""Execute the comparison protocol and print the evidence table used in review.md.

    python3 -I docs/comparison-review/check_protocol.py

Reads the same fixtures as check_claims.py, runs each pair at the level the
review uses, and prints the verdict plus the dimensions that drove it.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import protocol as pr  # noqa: E402

from check_claims import EXAMPLES, ONE, P1, P2, P3, W8, load, simulate  # noqa: E402

DIMENSIONS = ('document', 'planning', 'scenario', 'signoff', 'basis', 'probes', 'course')


def flatten(report):
    dims = {}
    for key in DIMENSIONS:
        if key not in report['dimensions']:
            continue
        value = report['dimensions'][key]
        if key == 'basis':
            dims[key] = {field: value.get(field) for field in ('known', 'assumed', 'rule_equal', 'budgets_equal')}
        elif key == 'probes':
            dims[key] = [probe.get('admissibility_equal') for probe in value]
        elif isinstance(value, dict) and 'equal' in value:
            dims[key] = value['equal']
        else:
            dims[key] = value
    return dims


def emit(label, report):
    print(json.dumps({'case': label, 'verdict': report['verdict'],
                      'dimensions': flatten(report),
                      'evidence_needed': report['evidence_needed']}, ensure_ascii=False))


def main():
    fixtures = {name: load(name) for name in
                ('base', 'A-rebuild', 'B-zone', 'C-warmup', 'D-rule', 'E-relabel', 'F-inert', 'G-absolute')}
    base = fixtures['base']
    ceiling = pr.rule_manifest()
    floor = pr.rule_manifest(rounding='floor')

    def run(name, plan=P1, rule=ceiling, pressure=None):
        return pr.Run.build(fixtures[name], plan, pressure=pressure, rule=rule)

    cases = [
        ('A/P1 C2', run('base'), run('A-rebuild'), 'C2-signoff', {}),
        ('A/P1 C3', run('base'), run('A-rebuild'), 'C3-course', {}),
        ('A/P1 C1', run('base'), run('A-rebuild'), 'C1-planning', {}),
        ('E/P1 C2', run('base'), run('E-relabel'), 'C2-signoff', {}),
        ('E/P1 C3', run('base'), run('E-relabel'), 'C3-course', {}),
        ('F/P1 C2', run('base'), run('F-inert'), 'C2-signoff', {}),
        ('B/P1 C2 require', run('base'), run('B-zone'), 'C2-signoff', {}),
        ('B/P1 C2 zones', run('base'), run('B-zone'), 'C2-signoff', {'topology_policy': 'zones'}),
        ('B/P1 C2 ignore', run('base'), run('B-zone'), 'C2-signoff', {'topology_policy': 'ignore'}),
        ('B/P1 C2 ignore + probes', run('base'), run('B-zone'), 'C2-signoff',
         {'topology_policy': 'ignore', 'probes': [P2, P3]}),
        ('B/P1 C3', run('base'), run('B-zone'), 'C3-course', {}),
        ('B/P2 C2', run('base', P2), run('B-zone', P2), 'C2-signoff', {}),
        ('C/P1 C2', run('base'), run('C-warmup'), 'C2-signoff', {}),
        ('C/P1 C3', run('base'), run('C-warmup'), 'C3-course', {}),
        ('C/P3 C2', run('base', P3), run('C-warmup', P3), 'C2-signoff', {}),
        ('G/base C2 (same rule)', run('base'), run('G-absolute'), 'C2-signoff', {}),
        ('G/base C4 (same rule)', run('base'), run('G-absolute'), 'C4-justification', {}),
        ('base/P1 ceil vs floor C4', run('base'), run('base', rule=floor), 'C4-justification', {}),
        ('G/P1 ceil vs floor C4', run('G-absolute'), run('G-absolute', rule=floor), 'C4-justification', {}),
        ('D/base C2 66 vs 67', run('base'), run('D-rule'), 'C2-signoff', {}),
        ('D/base C4 66 vs 67', run('base'), run('D-rule'), 'C4-justification', {}),
        ('plan mismatch P1 vs P2', run('base', P1), run('base', P2), 'C2-signoff', {}),
        ('pressure mismatch', run('base'), run('base', pressure={'offline': ['tern-reed']}),
         'C2-signoff', {}),
        ('pressure inert', run('base'), run('base', pressure={'offline': ['rail-mist']}),
         'C2-signoff', {}),
    ]
    for label, left, right, level, options in cases:
        emit(label, pr.compare_runs(left, right, level, **options))

    record = {'inputs': {'waves': run('A-rebuild').waves,
                         'pressure': run('A-rebuild').pressure},
              'result': run('A-rebuild').result}
    historical = pr.Run.from_record(fixtures['A-rebuild'], record)
    emit('historical record, rule unknown', pr.compare_runs(run('base'), historical, 'C2-signoff'))
    emit('historical record, rule assumed', pr.compare_runs(run('base'), historical, 'C2-signoff',
                                                            allow_unknown_rule=True))

    for label, left, right in (
        ('G/P1 troughs (same rule, same content verdict)', run('base'), run('G-absolute')),
        ('C/P1 troughs', run('base'), run('C-warmup')),
        ('C/P3 troughs', run('base', P3), run('C-warmup', P3)),
        ('B/P1 troughs', run('base'), run('B-zone')),
    ):
        trace_left = pr.course_trace(left.snapshot, left.waves, left.rule)
        trace_right = pr.course_trace(right.snapshot, right.waves, right.rule)
        print(json.dumps({'case': label, 'left': pr.troughs(trace_left),
                          'right': pr.troughs(trace_right)}, ensure_ascii=False))
    print(json.dumps({'case': 'W4 vs W8 endpoint',
                      'left': simulate(base, P1)['availability'],
                      'right': simulate(base, W8)['availability']}, ensure_ascii=False))
    print(json.dumps({'case': 'reachable desired', 'values': pr.reachable_desired(base)}, ensure_ascii=False))
    print(json.dumps({'case': 'normal form base', 'value': pr.budget_normal_form(base, ceiling)},
                     ensure_ascii=False))
    print(json.dumps({'case': 'normal form G', 'value': pr.budget_normal_form(fixtures['G-absolute'], ceiling)},
                     ensure_ascii=False))
    print(json.dumps({'case': 'divergence base vs G',
                      'value': pr.budget_divergence(pr.budget_normal_form(base, ceiling),
                                                    pr.budget_normal_form(fixtures['G-absolute'], ceiling))},
                     ensure_ascii=False))
    print(json.dumps({'case': 'divergence base ceil vs floor',
                      'value': pr.budget_divergence(pr.budget_normal_form(base, ceiling),
                                                    pr.budget_normal_form(base, floor))},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
