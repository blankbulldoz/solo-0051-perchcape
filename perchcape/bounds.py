"""Sweep extra reserve deductions and separate certified ranges from sampled points."""
from dataclasses import asdict

from . import RULESET, scenario
from .capacity import NodeCapacity
from .errors import InputError
from .fields import text
from .rehearsal import simulate
from .scenario import reservations
from .state import State

AXES = ('cpu', 'memory', 'slots')
MAX_RUNS = 600
MAX_TOTAL_RUNS = 2400
MAX_BANDS = 160
MAX_POINTS = 24


class _Budget(Exception):
    """The scan reached its bounded number of rehearsal runs."""


def view(snapshot, raw, scope='node'):
    waves = scenario.read(raw, snapshot)
    stress = scenario.pressure(raw.get('pressure') or {}, snapshot)
    chosen = text(raw.get('scope', scope), '扫描范围')
    if chosen not in ('node', 'zone'):
        raise InputError('扫描范围必须是 node 或 zone')
    nodes = snapshot.by('nodes')
    state = State.from_snapshot(snapshot, stress['offline'])
    capacity = NodeCapacity(nodes, state.replicas.values(), reservations(stress))
    free = {name: asdict(capacity.available(name)) for name in nodes}
    base = simulate(snapshot, waves, stress)
    budget = dict(left=MAX_TOTAL_RUNS)
    targets = []
    for target in _groups(nodes, stress['offline'], chosen):
        entry = dict(target, axes={})
        if target['offline']:
            entry['skipped'] = dict(code='node_offline')
        else:
            for axis in AXES:
                entry['axes'][axis] = _sweep(snapshot, waves, stress, target, axis,
                                             min(free[name][axis] for name in target['nodes']), budget)
            entry['sensitive_axis'] = _sensitive(entry['axes'])
        targets.append(entry)
    return dict(ruleset=RULESET, snapshot=snapshot.id, label=snapshot.data['label'], scope=chosen,
                waves=waves, pressure=stress, status=base['status'], targets=targets,
                zones=_zones(targets), summary=_summary(targets))


def _groups(nodes, offline, scope):
    zones = {}
    for name, node in nodes.items():
        zones.setdefault(node['zone'], []).append(name)
    if scope == 'node':
        for name, node in sorted(nodes.items(), key=lambda item: (item[1]['zone'], item[0])):
            yield dict(kind='node', name=name, zone=node['zone'], nodes=[name],
                       offline=name in offline, excluded=[])
        return
    for zone in sorted(zones):
        members = sorted(zones[zone])
        active = [name for name in members if name not in offline]
        yield dict(kind='zone', name=zone, zone=zone, nodes=active, offline=not active,
                   excluded=sorted(set(members) & set(offline)))


def _summary(targets):
    axes = [row for target in targets for row in target['axes'].values()]
    limits = [row for row in axes if row['guaranteed'] is None or row['first_counterexample']]
    return dict(targets=len(targets), axes=len(axes), sampled_points=sum(row['coverage']['sampled'] for row in axes),
                complete=all(row['coverage']['complete'] for row in axes),
                truncated=any(row['coverage']['truncated'] for row in axes),
                counterexamples=sum(1 for row in axes if row['first_counterexample']),
                guarantees=sum(1 for row in axes if row['guaranteed']), limits=len(limits))


def _sweep(snapshot, waves, stress, target, axis, extent, budget):
    """Split 0..extent into bands that each share one full placement signature."""
    extent = max(0, extent)
    runs = {'count': 0}
    cache = {}

    def run(value):
        if value in cache:
            return cache[value]
        if runs['count'] >= MAX_RUNS or budget['left'] <= 0:
            raise _Budget()
        runs['count'] += 1
        budget['left'] -= 1
        pressure = _point(stress, target['nodes'], axis, value)
        trace = {}
        result = simulate(snapshot, waves, pressure, trace)
        events = _events(trace)
        cache[value] = dict(
            pressure=pressure, events=events, status=result['status'],
            signature=_signature(events, trace.get('waves', [])),
            landings=_landings(events), blocker=_blocker(result), budgets=_budget_evidence(result))
        return cache[value]

    bands = []
    truncated = False
    pending = [(0, extent)]
    while pending:
        lo, hi = pending.pop()
        if len(bands) >= MAX_BANDS:
            truncated = True
            break
        try:
            low = run(lo)
            cuts = sorted(value for value in _thresholds(low['events'], target['nodes'], axis, lo)
                          if lo < value <= hi)
        except _Budget:
            truncated = True
            break
        if cuts:
            pending.append((cuts[0], hi))
            pending.append((lo, cuts[0] - 1))
            continue
        try:
            high = run(hi)
        except _Budget:
            truncated = True
            break
        certified = low['signature'] == high['signature']
        if certified or lo == hi:
            bands.append(dict(**{'from': lo, 'to': hi}, status=low['status'], certified=certified,
                              landings=low['landings']))
            continue
        middle = (lo + hi) // 2
        pending.append((middle + 1, hi))
        pending.append((lo, middle))
    return _report(sorted(bands, key=lambda band: band['from']), extent, runs['count'], truncated,
                   target['nodes'], axis, run)


def _events(trace):
    return [entry for entry in trace.get('placements', []) if entry.get('kind') in ('order', 'place')]


def _signature(events, waves):
    steps = []
    for entry in events:
        order = tuple(pod['pod'] for pod in entry.get('pods', []))
        steps.append((entry['wave'], entry['kind'], entry.get('pod'), order,
                      entry.get('chosen'), tuple(entry.get('eligible', [])))
                     )
    outcomes = tuple((wave['index'], wave['status'], wave['blocker']) for wave in waves)
    return tuple(steps), outcomes


def _landings(events):
    rows = []
    for entry in events:
        if entry.get('kind') != 'place':
            continue
        rows.append(dict(wave=entry['wave'], pod=entry['pod'], to_node=entry.get('chosen')))
    return sorted(rows, key=lambda item: (item['wave'], item['pod']))


def _blocker(result):
    for wave in result['waves']:
        if wave['status'] == 'blocked':
            return dict((key, value) for key, value in wave['blocker'].items() if key != 'candidates') | \
                dict(wave=wave['index'])
    return None


def _budget_evidence(result):
    for wave in result['waves']:
        if wave['status'] == 'blocked' and wave['blocker']['code'] == 'budget':
            return [dict(budget=row['budget'], ready=row['ready'], after=row['after'], minimum=row['minimum'],
                         lost=row['lost']) for row in wave['budgets'] if not row['allowed']]
    return []


def _point(stress, nodes, axis, value):
    """The exact pressure payload a caller can post back to POST rehearsals."""
    reserves = {name: dict(amounts) for name, amounts in stress['reserves'].items()}
    if value:
        for name in nodes:
            amounts = reserves.setdefault(name, {'cpu': 0, 'memory': 0, 'slots': 0})
            amounts[axis] = amounts.get(axis, 0) + value
    return dict(offline=list(stress['offline']), reserves=reserves)


def _thresholds(events, nodes, axis, origin):
    """Deduction values just above ``origin`` where one placement decision can flip."""
    points = set()
    for entry in events:
        if entry['kind'] == 'order':
            for pod in entry['pods']:
                points.update(_eligibility(entry['available'], nodes, axis, origin,
                                           pod['request'][axis], pod['eligible']))
            continue
        if entry.get('chosen') is None:
            continue
        points.update(_eligibility(entry['available'], nodes, axis, origin,
                                   entry['request'][axis], entry['eligible']))
        for chosen in set(entry['eligible']) & set(nodes):
            for other in set(entry['eligible']) - set(nodes):
                points.update(_preference(entry['available'][chosen], entry['available'][other], axis, origin))
    return points


def _eligibility(available, nodes, axis, origin, need, eligible):
    # Only the swept nodes lose capacity as the deduction grows; other eligibility facts stay fixed.
    return [origin + available[name][axis] - need + 1 for name in eligible if name in nodes]


def _preference(chosen, other, axis, origin):
    # The preference key is (free.memory, free.cpu, free.slots, name); only the first differing axis matters.
    for key in ('memory', 'cpu', 'slots'):
        if key == axis:
            difference = chosen[key] - other[key]
            return [origin + difference, origin + difference + 1]
        if chosen[key] != other[key]:
            return []
    return []


def _report(bands, extent, runs, truncated, nodes, axis, run):
    covered = -1
    for band in bands:
        if band['from'] != covered + 1:
            break
        covered = band['to']
    guaranteed = None
    end = -1
    for band in bands:
        if band['from'] != end + 1 or band['status'] != 'completed' or not band['certified']:
            break
        end = band['to']
    if end >= 0:
        guaranteed = dict(**{'from': 0, 'to': end}, fraction=None if not extent else round(end / extent, 4))
    failing = next((band for band in bands if band['status'] != 'completed'), None)
    counterexample = None
    if failing is not None:
        counterexample = _evidence(run(failing['from'])) | dict(value=failing['from'], status=failing['status'])
    samples = []
    points = sorted({value for band in bands for value in (band['from'], band['to']) if value > end})
    for value in points[:MAX_POINTS]:
        band = next(item for item in bands if item['from'] <= value <= item['to'])
        observation = run(value)
        samples.append(_evidence(observation) | dict(
            value=value, status=observation['status'],
            certified=band['certified'] and band['status'] == observation['status']))
    transitions = []
    previous = None
    for band in bands:
        if band['landings'] != previous:
            transitions.append(_evidence(run(band['from'])) | dict(
                **{'from': band['from'], 'to': band['to']}, status=band['status'], certified=band['certified']))
        previous = band['landings']
    again = [_evidence(run(band['from'])) | dict(
        **{'from': band['from'], 'to': band['to']}, certified=band['certified'])
        for band in bands if band['from'] > end and band['status'] == 'completed']
    return dict(
        extent=extent, guaranteed=guaranteed, first_counterexample=counterexample,
        transitions=transitions[:MAX_POINTS], safe_again=again[:MAX_POINTS], samples=samples,
        bands=[dict(**{'from': band['from'], 'to': band['to']}, status=band['status'],
                    certified=band['certified']) for band in bands],
        coverage=dict(**{'from': 0, 'to': covered}, complete=covered == extent, truncated=truncated,
                      runs=runs, bands=len(bands), sampled=len(samples)))


def _evidence(observation):
    return dict(pressure=observation['pressure'], blocker=observation['blocker'],
                budgets=observation['budgets'], landings=observation['landings'])


def _sensitive(axes):
    ranked = []
    for axis in AXES:
        guaranteed = axes[axis]['guaranteed']
        fraction = guaranteed['fraction'] if guaranteed else 0
        ranked.append((fraction if fraction is not None else 0, AXES.index(axis), axis))
    axis = min(ranked)[2]
    guaranteed = axes[axis]['guaranteed']
    limited = any(axes[name]['first_counterexample'] for name in AXES)
    return dict(axis=axis if limited else None,
                fraction=1.0 if not limited else (None if guaranteed is None else guaranteed['fraction']),
                value=(guaranteed['to'] if limited and guaranteed else None))


def _zones(targets):
    zones = {}
    for target in targets:
        sensitive = target.get('sensitive_axis')
        if target['kind'] != 'node' or not sensitive or sensitive['axis'] is None:
            continue
        row = dict(node=target['name'], axis=sensitive['axis'], fraction=sensitive['fraction'])
        if target['zone'] not in zones or _tighter(row, zones[target['zone']]):
            zones[target['zone']] = row
    return zones


def _tighter(row, current):
    if row['fraction'] is None:
        return False
    return current['fraction'] is None or row['fraction'] < current['fraction']
