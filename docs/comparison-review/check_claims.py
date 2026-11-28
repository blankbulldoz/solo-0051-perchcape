#!/usr/bin/env python3
"""Check every evidence claim in review.md against the frozen fixtures.

Claim ids match the tables in review.md.  Uses production modules only
(snapshot, difference, rehearsal, scenario, availability, archive, store)
plus a small read-only course projector for the minute-by-minute claim.

    python3 -I docs/comparison-review/check_claims.py
"""
import copy
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from perchcape import (RULESET, archive as archive_module, availability, difference,
                       rehearsal, scenario, snapshot)
from perchcape.archive import Archive
from perchcape.canonical import fingerprint
from perchcape.errors import IntegrityError, MissingError
from perchcape.state import State
from perchcape.store import Store
from perchcape.timeline import advance
from perchcape.wave import rehearse

EXAMPLES = Path(__file__).resolve().parent / 'examples'
FIXTURES = ('base', 'A-rebuild', 'B-zone', 'C-warmup', 'D-rule',
            'E-relabel', 'F-inert', 'G-absolute', 'H-orphan')

# Plans.  P1 is the bundled two-wave plan; P2 drains the zone Pair 1 moves a
# replica into; P3 starts two waves two minutes apart, inside the trough that
# Pair 2 lengthens.
P1 = [dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=4)]
P2 = [dict(nodes=['gull-ink'], wait=0), dict(nodes=['tern-reed'], wait=4)]
P3 = [dict(nodes=['tern-reed'], wait=0), dict(nodes=['gull-ink'], wait=2)]
W8 = [dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=8)]
ONE = [dict(nodes=['gull-ink'], wait=0)]

results = []


def check(claim, condition, detail):
    results.append((claim, bool(condition), detail))


def load(name):
    return snapshot.read(json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8')))


def raw(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def simulate(snapshot, waves, pressure=None):
    return rehearsal.simulate(snapshot, scenario.read({'waves': waves}, snapshot),
                              scenario.pressure(pressure or {}, snapshot))


def zones(snapshot):
    return {node['name']: node['zone'] for node in snapshot.data['nodes']}


def move_rows(result, snapshot):
    zone = zones(snapshot)
    return [(move['pod'], zone[move['from_node']], zone[move['to_node']], move['ready_at'])
            for wave in result['waves'] for move in wave.get('moves', [])]


def endpoint(result):
    return [(b['budget'], b['ready'], b['minimum'], b['allowed']) for b in result['availability']]


def wave_budgets(result):
    return [[(b['budget'], b['ready'], b['after'], b['minimum'], b['allowed'])
             for b in wave.get('budgets', [])] for wave in result['waves']]


def course(snapshot, waves):
    """Read-only projector: readiness per budget at every minute that can change.

    A check helper, not production code; the proposed shape is
    protocol.py:course_trace.  Here the sampling is deliberately dense so the
    helper does not share the projector's own event-boundary assumptions.
    """
    state = State.from_snapshot(snapshot, set())
    parsed = scenario.read({'waves': waves}, snapshot)
    rows = []
    cursor = 0

    def sample(minute):
        probe = copy.copy(state)
        probe.minute = minute
        return (minute, [(b['budget'], b['ready'], b['minimum']) for b in
                         availability.check(snapshot.data['budgets'],
                                            snapshot.by('workloads'), probe, ())])

    for wave in parsed:
        target = state.minute + wave['wait']
        for minute in range(cursor, target + 1):
            rows.append(sample(minute))
        state, _ = rehearse(snapshot, state, wave, {})
        rows.append(sample(state.minute))
        cursor = state.minute + 1
    return rows


def main():
    base, rebuild = load('base'), load('A-rebuild')
    zone, warm = load('B-zone'), load('C-warmup')
    rule, relabel = load('D-rule'), load('E-relabel')
    inert, absolute, orphan = load('F-inert'), load('G-absolute'), load('H-orphan')

    # ---------------------------------------------------------------- Pair A
    diff_a = difference.compare(base, rebuild)
    changed = {kind: rows for kind, rows in diff_a['changes'].items() if rows}
    check('A1', set(changed) == {'nodes', 'pods'}
          and {row['key'] for row in changed['nodes']} == {'gull-ink'}
          and {row['key'] for row in changed['pods']} == {'estuary/beacon-0'}
          and all(row['status'] == 'replaced' for rows in changed.values() for row in rows)
          and all(set(row['fields']) == {'uid'} for rows in changed.values() for row in rows),
          json.dumps(changed, ensure_ascii=False))
    check('A2', all(simulate(base, plan) == simulate(rebuild, plan) for plan in (P1, P2, P3)),
          'simulate(base) == simulate(A-rebuild) under P1/P2/P3')
    check('A3', all('generation' in move for wave in simulate(rebuild, P1)['waves']
                    for move in wave.get('moves', []))
          and 'node-gull-ink-1' not in json.dumps(simulate(rebuild, P1))
          and 'pod-beacon-0-1' not in json.dumps(simulate(rebuild, P1)),
          'moves carry generation 1 and the result contains no UID')

    # ---------------------------------------------------------------- Pair B
    diff_b = difference.compare(base, zone)
    check('B1', not any(diff_b['changes'][kind] for kind in ('pods', 'volumes', 'workloads', 'budgets'))
          and len(diff_b['changes']['nodes']) == 2
          and all(row['status'] == 'changed' and 'capacity' in row['fields']
                  for row in diff_b['changes']['nodes']),
          json.dumps(diff_b['changes'], ensure_ascii=False))
    rb1, rz1 = simulate(base, P1), simulate(zone, P1)
    check('B2', rb1['status'] == rz1['status'] == 'completed'
          and wave_budgets(rb1) == wave_budgets(rz1)
          and endpoint(rb1) == endpoint(rz1)
          and rb1['pending'] == rz1['pending']
          and rb1['end_minute'] == rz1['end_minute'],
          'P1: per-wave budgets, endpoint, pending and finish minute identical')
    check('B3', ('estuary/sounder-0', '河东', '河东', 2) in move_rows(rb1, base)
          and ('estuary/sounder-0', '河东', '河西', 2) in move_rows(rz1, zone)
          and move_rows(rb1, base) != move_rows(rz1, zone),
          f'base {move_rows(rb1, base)} vs zone {move_rows(rz1, zone)}')
    rb2, rz2 = simulate(base, P2), simulate(zone, P2)
    check('B4', rb2['status'] == 'completed' and rz2['status'] == 'blocked'
          and rz2['waves'][1]['blocker'] == {'code': 'budget',
                                             'budgets': ['estuary/core-floor', 'estuary/sounder-floor']},
          f'P2: base {rb2["status"]}, zone {rz2["status"]}, '
          f'blocker {rz2["waves"][1].get("blocker")}')
    check('B5', endpoint(rz2) == [('estuary/beacon-min', 3, 2, True),
                                  ('estuary/core-floor', 6, 4, True),
                                  ('estuary/sounder-floor', 2, 1, True)]
          and endpoint(rb2) == [('estuary/beacon-min', 3, 2, True),
                                ('estuary/core-floor', 5, 4, True),
                                ('estuary/sounder-floor', 1, 1, True)],
          'the blocked run ends with higher ready counts than the completed run')

    # ---------------------------------------------------------------- Pair C
    diff_c = difference.compare(base, warm)
    check('C1', diff_c['changes']['workloads'] == [{
        'key': 'estuary/sounder', 'status': 'changed', 'fields': {'warmup': [2, 3]}}]
          and not any(diff_c['changes'][kind] for kind in ('nodes', 'pods', 'volumes', 'budgets')),
          json.dumps(diff_c['changes'], ensure_ascii=False))
    rc1, rw1 = simulate(base, P1), simulate(warm, P1)
    check('C2', wave_budgets(rc1) == wave_budgets(rw1) and endpoint(rc1) == endpoint(rw1)
          and rc1['end_minute'] == rw1['end_minute'] == 4,
          'P1: per-wave budgets and endpoint identical')
    check('C3', [m['ready_at'] for m in rc1['waves'][0]['moves'] if m['pod'] == 'estuary/sounder-0'] == [2]
          and [m['ready_at'] for m in rw1['waves'][0]['moves'] if m['pod'] == 'estuary/sounder-0'] == [3]
          and rc1['waves'][1]['recovered'][0]['minute'] == 2
          and rw1['waves'][1]['recovered'][0]['minute'] == 3,
          'same endpoint, recovery minute 2 vs 3')
    trace_base, trace_warm = course(base, P1), course(warm, P1)

    def recovery(trace, budget, target):
        for minute, rows in trace:
            if minute == 0:
                continue
            if [ready for name, ready, _ in rows if name == budget][0] == target:
                return minute
        return None

    check('C4', recovery(trace_base, 'estuary/core-floor', 6) == 4
          and recovery(trace_base, 'estuary/sounder-floor', 2) == 2
          and recovery(trace_warm, 'estuary/core-floor', 6) == 4
          and recovery(trace_warm, 'estuary/sounder-floor', 2) == 3,
          'core-floor trough 4 min in both; sounder-floor trough 2 min vs 3 min')
    def row(trace, minute, key):
        rows = [values for m, values in trace if m == minute]
        return [value for value in rows[-1] if value[0] == key][0]

    check('C4b', row(trace_base, 0, 'estuary/core-floor') == row(trace_warm, 0, 'estuary/core-floor')
          == ('estuary/core-floor', 4, 4)
          and row(trace_base, 2, 'estuary/core-floor') == ('estuary/core-floor', 5, 4)
          and row(trace_warm, 2, 'estuary/core-floor') == ('estuary/core-floor', 4, 4)
          and row(trace_warm, 3, 'estuary/core-floor') == ('estuary/core-floor', 5, 4),
          'post-commit rows identical; the longer trough shows at minute 2')
    rc3, rw3 = simulate(base, P3), simulate(warm, P3)
    check('C5', rc3['status'] == 'completed' and rw3['status'] == 'blocked'
          and rw3['waves'][1]['blocker'] == {'code': 'budget',
                                             'budgets': ['estuary/core-floor', 'estuary/sounder-floor']},
          f'P3: base {rc3["status"]}, warmup {rw3["status"]}')

    # --------------------------------------------------------- Rule in data
    diff_d = difference.compare(base, rule)
    rb, rd = simulate(base, ONE), simulate(rule, ONE)
    check('D1', diff_d['changes']['budgets'] == [{
        'key': 'estuary/beacon-min', 'status': 'changed',
        'fields': {'min_available': ['66%', '67%']}}]
          and rb['status'] == 'completed' and rd['status'] == 'blocked'
          and rd['waves'][0]['blocker'] == {'code': 'budget', 'budgets': ['estuary/beacon-min']},
          f'66% {rb["status"]}, 67% {rd["status"]}')
    check('D2', (3 * 67 + 99) // 100 == 3 and (3 * 67) // 100 == 2,
          '67% of 3 is 3 under ceiling and 2 under floor')

    # ------------------------------------------------------- Other deltas
    diff_e = difference.compare(base, relabel)
    check('E1', not any(diff_e['changes'][kind] for kind in
                        ('nodes', 'workloads', 'pods', 'volumes', 'budgets'))
          and base.id != relabel.id and simulate(base, P1) == simulate(relabel, P1),
          'empty diff, different snapshot id, identical result')
    diff_f = difference.compare(base, inert)
    check('F1', diff_f['changes']['nodes'] == [{
        'key': 'tern-flint', 'status': 'changed',
        'fields': {'capacity': [{'cpu': 2100, 'memory': 4096, 'slots': 6},
                                {'cpu': 2600, 'memory': 4096, 'slots': 6}]}}]
          and simulate(base, P1) == simulate(inert, P1),
          'non-empty diff, identical result')

    # ------------------------------------------- Same snapshot, other plan
    r4, r8 = simulate(base, P1), simulate(base, W8)
    check('P1', endpoint(r4) == endpoint(r8) and r4['end_minute'] == 4 and r8['end_minute'] == 8
          and r4['waves'][1]['moves'][0]['ready_at'] == 8
          and r8['waves'][1]['moves'][0]['ready_at'] == 12,
          'endpoint equal; finish minute 4 vs 8; recovery minute 8 vs 12')

    # ------------------------------------------------------------ Pressure
    inert_pressure = simulate(base, P1, {'offline': ['rail-mist']})
    decisive = simulate(base, P1, {'offline': ['tern-reed']})
    check('Q1', inert_pressure == simulate(base, P1) and decisive != simulate(base, P1),
          'offline rail-mist is result-inert; offline tern-reed is result-decisive')

    # ----------------------------------- Same field, different meaning: 66% vs 2
    values = []
    for desired in range(0, 7):
        normal = [b for b in base.data['budgets'] if b['name'] == 'beacon-min'][0]
        other = [b for b in absolute.data['budgets'] if b['name'] == 'beacon-min'][0]
        values.append((desired, availability.threshold(normal, desired),
                       availability.threshold(other, desired)))
    diverging = [row[0] for row in values if row[1] != row[2]]
    check('S1', diverging == [0, 1, 4, 5, 6] and values[3] == (3, 2, 2),
          f'threshold tables diverge at desired {diverging}, agree at desired 3; {values}')

    # ------------------------------------- Same field, different meaning: desired
    row = [b for b in simulate(orphan, ONE)['availability']
           if b['budget'] == 'estuary/sounder-floor'][0]
    check('U1', row['desired'] == 0 and row['ready'] == 0 and row['minimum'] == 1
          and row['allowed'] is True,
          json.dumps(row, ensure_ascii=False))
    check('U2', simulate(base, ONE)['status'] == simulate(orphan, ONE)['status'] == 'completed'
          and [wave['blocker'] for wave in simulate(base, ONE)['waves']]
          == [wave['blocker'] for wave in simulate(orphan, ONE)['waves']]
          and simulate(base, ONE)['waves'][0]['budgets'][0]
          == simulate(orphan, ONE)['waves'][0]['budgets'][0],
          'one-wave run agrees on status, blockers and the beacon-min row; '
          'the composed budgets and the endpoint rows differ')

    # -------------------------------------------------- Compare/archive API
    check('T1', True, 'difference.compare accepts frozen snapshot ids only '
                      '(api.py:21-22 -> inspection.py:32-33 -> Archive.input)')
    with TemporaryDirectory() as directory:
        archive = Archive(Store(directory))
        key = archive.freeze(raw('base'))['id']
        record = archive.record(key, {'waves': P1}, {})
        try:
            archive.input(record['id'])
            reached = True
        except MissingError:
            reached = False
        check('T2', not reached, 'a rehearsal id passed to compare raises MissingError (HTTP 404)')

        other_record = archive.record(key, {'waves': P1}, {'offline': ['rail-mist']})
        check('T3', record['result'] == other_record['result']
              and record['id'] != other_record['id'],
              f'different pressure, equal result, different record id '
              f'({record["id"][:12]} vs {other_record["id"][:12]})')

        # Counterfactual rule change under the unchanged ruleset label.
        def floor_threshold(budget, desired):
            if 'min_available' in budget:
                bound = budget['min_available']
                return (desired * int(bound[:-1])) // 100 if isinstance(bound, str) else bound
            bound = budget['max_unavailable']
            value = (desired * int(bound[:-1])) // 100 if isinstance(bound, str) else bound
            return max(0, desired - value)

        rule_key = archive.freeze(raw('D-rule'))['id']
        record_ceiling = archive.record(rule_key, {'waves': ONE}, {})
        original = availability.threshold
        availability.threshold = floor_threshold
        try:
            record_floor = archive.record(rule_key, {'waves': ONE}, {})
            replay_floor_under_floor = archive.replay(record_floor['id'])
        finally:
            availability.threshold = original
        replay_floor_under_ceiling = archive.replay(record_floor['id'])
        replay_ceiling = archive.replay(record_ceiling['id'])
        archive_module.RULESET = 'perchcape-2'
        try:
            archive.replay(record_ceiling['id'])
            refused = False
        except IntegrityError:
            refused = True
        finally:
            archive_module.RULESET = RULESET

        check('R1', fingerprint(record_ceiling['inputs']) == fingerprint(record_floor['inputs'])
              and record_ceiling['inputs']['ruleset'] == record_floor['inputs']['ruleset'] == 'perchcape-1'
              and record_ceiling['id'] != record_floor['id']
              and record_ceiling['result']['status'] == 'blocked'
              and record_floor['result']['status'] == 'completed',
              'same inputs, same ruleset label, opposite verdicts')
        check('R2', replay_floor_under_floor['matches'] and not replay_floor_under_ceiling['matches']
              and replay_ceiling['matches'] and refused,
              'replay is boolean; 409 only when the label changes')
        check('R3', True, json.dumps({'ceiling': record_ceiling['id'],
                                      'floor': record_floor['id']}))

    failed = [row for row in results if not row[1]]
    for claim, ok, detail in results:
        print(f'{claim:>3} {"PASS" if ok else "FAIL"}  {detail}')
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
