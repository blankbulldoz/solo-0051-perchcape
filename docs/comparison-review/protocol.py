#!/usr/bin/env python3
"""Prototype of the comparison protocol proposed in review.md.

This module is a design artifact, not part of the shipped service.  It turns
the review's vocabulary into executable projections so every claim in the
review can be checked against the frozen fixtures:

    C0 document      - the same normalized snapshot bytes
    C1 planning      - the same planning content, instance UIDs ignored
    C2 sign-off      - the same result under the same scenario and basis,
                       split into admissibility and topology
    C3 course        - the same readiness course, including trough geometry
    C4 justification - the same basis: rule manifest and per-budget threshold
                       normal form

Precedence: not-comparable > undecidable > signoff-differs > latent >
justification-differs > course-differs > equivalent.

Use only under `python3 -I`; importing perchcape from the repository root is
intentional.
"""
import copy
from contextlib import contextmanager
from dataclasses import dataclass

from perchcape import RULESET, availability, rehearsal, scenario
from perchcape.canonical import fingerprint
from perchcape.state import State
from perchcape.wave import rehearse

COLLECTIONS = ('nodes', 'workloads', 'pods', 'volumes', 'budgets')
LEVELS = ('C0-document', 'C1-planning', 'C2-signoff', 'C3-course', 'C4-justification')
TOPOLOGY_POLICIES = ('ignore', 'zones', 'require')
VERDICTS = ('not-comparable', 'undecidable', 'signoff-differs', 'latent',
            'justification-differs', 'course-differs', 'equivalent')

DEFAULT_RULE = {
    'id': RULESET,
    'rounding': 'ceiling',
    'denominator': 'owners-of-selected',
    'warmup': 'workload-at-placement',
    'placement_order': 'most-constrained,-memory,-cpu,key',
    'placement_preference': 'min(free.memory,free.cpu,free.slots,name)',
    'targets_closed_before_placement': True,
    'blocked_wave_rolls_back': True,
    'skipped_after_block': True,
}

SIGNOFF_BUDGET_FIELDS = ('budget', 'desired', 'minimum', 'ready', 'after', 'allowed', 'lost', 'affected')
ENDPOINT_FIELDS = ('budget', 'desired', 'minimum', 'ready', 'allowed')


# ---------------------------------------------------------------- identities

def planning_content(snapshot):
    """The snapshot minus document metadata and object instance ids."""
    data = {kind: snapshot.data[kind] for kind in COLLECTIONS}
    data['nodes'] = [{field: value for field, value in item.items() if field != 'uid'}
                     for item in data['nodes']]
    data['pods'] = [{field: value for field, value in item.items() if field != 'uid'}
                    for item in data['pods']]
    return data


def planning_digest(snapshot):
    return fingerprint(planning_content(snapshot))


def scenario_content(waves, pressure):
    return {'waves': waves, 'pressure': pressure}


def scenario_digest(waves, pressure):
    return fingerprint(scenario_content(waves, pressure))


def rule_manifest(**overrides):
    manifest = dict(DEFAULT_RULE)
    manifest.update(overrides)
    return manifest


def rule_digest(manifest):
    return fingerprint(manifest)


def zones(snapshot):
    return {node['name']: node['zone'] for node in snapshot.data['nodes']}


# --------------------------------------------------------------- projections

def admissibility_projection(result):
    return {
        'status': result['status'],
        'waves': [{'index': wave['index'], 'status': wave['status'],
                   'blocker': wave.get('blocker'),
                   'budgets': [{field: budget[field] for field in SIGNOFF_BUDGET_FIELDS}
                               for budget in wave.get('budgets', [])]}
                  for wave in result['waves']],
        'endpoint': [{field: budget[field] for field in ENDPOINT_FIELDS}
                     for budget in result['availability']],
    }


def topology_projection(result, snapshot, zone_only=False):
    z = zones(snapshot)
    waves = []
    for wave in result['waves']:
        moves = [{'pod': move['pod'],
                  'from_zone': z[move['from_node']], 'to_zone': z[move['to_node']],
                  'generation': move['generation']}
                 if zone_only else
                 {'pod': move['pod'], 'from': move['from_node'], 'to': move['to_node'],
                  'from_zone': z[move['from_node']], 'to_zone': z[move['to_node']],
                  'generation': move['generation']}
                 for move in wave.get('moves', [])]
        waves.append({'index': wave['index'], 'moves': moves,
                      'retained': wave.get('retained', [])})
    return {
        'waves': waves,
        'drained': [z.get(name, name) for name in result['drained']] if zone_only else result['drained'],
        'pending': [{'pod': item['pod'], 'node': z.get(item['node'], item['node'])} if zone_only
                    else {'pod': item['pod'], 'node': item['node']}
                    for item in result['pending']],
    }


def signoff_projection(result, snapshot, topology_policy='require'):
    projection = {'admissibility': admissibility_projection(result)}
    if topology_policy != 'ignore':
        projection['topology'] = topology_projection(result, snapshot, topology_policy == 'zones')
    return projection


def audit_projection(result, snapshot):
    """Everything sign-off projects away, kept for the historical file."""
    return {
        'signoff': signoff_projection(result, snapshot),
        'end_minute': result['end_minute'],
        'waves': [{'index': wave['index'], 'minute': wave['minute'], 'wait': wave['wait'],
                   'recovered': wave['recovered'],
                   'moves': list(wave.get('moves', [])),
                   'pending': wave.get('pending')}
                  for wave in result['waves']],
        'pending': result['pending'],
    }


def lineage(left, right):
    """Instance-level identity movement between two snapshots."""
    from perchcape import difference
    changes = difference.compare(left, right)['changes']
    return {kind: [entry for entry in changes[kind] if entry['status'] in ('added', 'removed', 'replaced')]
            for kind in COLLECTIONS}


# ------------------------------------------------------------------- budgets

def threshold_for(manifest):
    """The executable threshold function for a rule manifest.

    Only `rounding` is behavioural here; other manifest fields are declarative
    and are compared by digest.  Production code must pass the rule into
    `availability.check` rather than patch a module global (see review §7.4).
    """
    rounding = manifest.get('rounding', 'ceiling')

    def threshold(budget, desired):
        minimum = 'min_available' in budget
        key = 'min_available' if minimum else 'max_unavailable'
        bound = budget[key]
        if isinstance(bound, str):
            value = (desired * int(bound[:-1])) // 100 if rounding == 'floor' \
                else (desired * int(bound[:-1]) + 99) // 100
        else:
            value = bound
        return value if minimum else max(0, desired - value)

    return threshold


def reachable_desired(snapshot):
    """All sums of workload desired values, i.e. the desired counts a selector
    built from workloads can produce.  Budgets select pods, and the denominator
    is the sum of desired over the workloads whose pods are selected."""
    values = {0}
    for workload in snapshot.data['workloads']:
        values |= {value + workload['desired'] for value in values}
    return sorted(values)


def budget_normal_form(snapshot, manifest):
    """Declared form and sampled table for every budget in the snapshot."""
    threshold = threshold_for(manifest)
    result = []
    for budget in snapshot.data['budgets']:
        key = 'min_available' if 'min_available' in budget else 'max_unavailable'
        bound = budget[key]
        result.append({
            'name': f'{budget["namespace"]}/{budget["name"]}',
            'mode': key,
            'bound': bound,
            'rounding': manifest.get('rounding'),
            'values': [[desired, threshold(budget, desired)]
                       for desired in reachable_desired(snapshot)],
        })
    return result


def budget_divergence(left_normal, right_normal):
    """Desired counts where two normal forms disagree, as reachable values."""
    divergence = []
    for before, after in zip(left_normal, right_normal):
        if before['name'] != after['name']:
            divergence.append({'budget': before['name'], 'reason': 'budget-set-differs'})
            continue
        for (desired, left_value), (_, right_value) in zip(before['values'], after['values']):
            if left_value != right_value:
                divergence.append({'budget': before['name'], 'desired': desired,
                                   'left': left_value, 'right': right_value})
    return divergence


# -------------------------------------------------------------------- course

def _budget_rows(snapshot, state, minute, manifest):
    probe = copy.copy(state)
    probe.minute = minute
    threshold = threshold_for(manifest)
    original = availability.threshold
    availability.threshold = threshold
    try:
        rows = availability.check(snapshot.data['budgets'], snapshot.by('workloads'), probe, ())
    finally:
        availability.threshold = original
    return [{'budget': row['budget'], 'ready': row['ready'], 'minimum': row['minimum'],
             'margin': row['ready'] - row['minimum']} for row in rows]


def course_trace(snapshot, waves, manifest=None):
    """Exact readiness course at every minute the state can change.

    Readiness is piecewise constant: `Replica.ready(minute)` only flips at
    `ready_at`, and a wave commit both advances the clock and introduces new
    `ready_at` values.  `wave.rehearse` performs the clock advance, so this
    projector samples each recovery minute strictly inside the wait window,
    the instant just before the commit, the commit itself, and every recovery
    minute still pending at the end.  O(budgets x (replicas + waves)) rows.
    """
    manifest = rule_manifest() if manifest is None else manifest
    state = State.from_snapshot(snapshot, set())
    parsed = scenario.read({'waves': waves}, snapshot)
    rows = [{'minute': 0, 'event': 'start', 'budgets': _budget_rows(snapshot, state, 0, manifest)}]
    kept = {(0, 'start')}

    def record(minute, event):
        if (minute, event) not in kept:
            rows.append({'minute': minute, 'event': event,
                         'budgets': _budget_rows(snapshot, state, minute, manifest)})
            kept.add((minute, event))

    for index, wave in enumerate(parsed, start=1):
        target = state.minute + wave['wait']
        for minute in sorted({replica.ready_at for replica in state.replicas.values()
                              if replica.ready_at is not None and state.minute < replica.ready_at <= target}):
            record(minute, 'ready')
        record(target, f'ready-before-{index}')
        with _rule_scope(manifest):
            state, result = rehearse(snapshot, state, wave, {})
        record(state.minute, f'commit-{index}:{result["status"]}')
        if result['status'] == 'blocked':
            for later in range(index + 1, len(parsed) + 1):
                record(state.minute, f'skip-{later}')
            break
    for minute in sorted({replica.ready_at for replica in state.replicas.values()
                          if replica.ready_at is not None and state.minute < replica.ready_at}):
        record(minute, 'ready')
    return sorted(rows, key=lambda row: (row['minute'], _order(row['event']), row['event']))


def _order(event):
    """Events at the same minute follow execution order: recoveries inside a
    wait window, then the pre-commit sample, then the commit, then skips."""
    if event == 'start':
        return 0
    if event == 'ready':
        return 1
    if event.startswith('ready-before'):
        return 2
    if event.startswith('commit'):
        return 3
    return 4


def troughs(trace):
    """Recovery segments after each commit: how long a budget stays below its
    pre-commit ready count.  Two plans can share every endpoint and still have
    troughs of different length; this is the geometry an audit reader needs.
    """
    commits = []
    for row in trace:
        if row['event'].startswith('commit-'):
            commits.append((int(row['event'].split('-')[1].split(':')[0]), row['minute'], row['budgets']))
    segments = []
    for index, minute, after in commits:
        before = _pre_commit(trace, index)
        for before_row, after_row in zip(before, after):
            if after_row['ready'] < before_row['ready']:
                recover = _recovery_minute(trace, minute, after_row['budget'], before_row['ready'])
                segments.append({
                    'wave': index, 'budget': after_row['budget'], 'commit_minute': minute,
                    'before': before_row['ready'], 'after': after_row['ready'],
                    'minimum': after_row['minimum'],
                    'recover_minute': recover,
                    'length': None if recover is None else recover - minute,
                })
    return segments


def _pre_commit(trace, index):
    for row in trace:
        if row['event'] == f'ready-before-{index}':
            return row['budgets']
    return trace[0]['budgets']


def _recovery_minute(trace, commit_minute, budget, target):
    for row in trace:
        if row['minute'] <= commit_minute:
            continue
        for entry in row['budgets']:
            if entry['budget'] == budget and entry['ready'] >= target:
                return row['minute']
    return None


# ------------------------------------------------------------------ compare

@dataclass(frozen=True)
class Run:
    snapshot: object
    waves: list
    pressure: dict
    result: dict
    rule: dict | None

    @classmethod
    def build(cls, snapshot, waves, pressure=None, rule=None):
        manifest = rule_manifest() if rule is None else rule
        stress = scenario.pressure(pressure or {}, snapshot)
        with _rule_scope(manifest):
            result = rehearsal.simulate(snapshot, scenario.read({'waves': waves}, snapshot), stress)
        return cls(snapshot, waves, stress, result, manifest)

    @classmethod
    def from_record(cls, snapshot, record, rule=None):
        """A historical run.  `rule` stays None when the archive holds only a
        ruleset label, which is today's case."""
        inputs = record['inputs']
        return cls(snapshot, inputs['waves'], inputs['pressure'], record['result'], rule)


@contextmanager
def _rule_scope(manifest):
    """Execute a rule manifest's rounding rule for code that reads the global."""
    threshold = availability.threshold
    try:
        availability.threshold = threshold_for(manifest)
        yield
    finally:
        availability.threshold = threshold


def _topology_equal(left, right, policy):
    a = topology_projection(left.result, left.snapshot, policy == 'zones')
    b = topology_projection(right.result, right.snapshot, policy == 'zones')
    return a == b


def _signoff(left, right, topology_policy):
    admissibility = admissibility_projection(left.result) == admissibility_projection(right.result)
    topology = None if topology_policy == 'ignore' else _topology_equal(left, right, topology_policy)
    return {'admissibility': admissibility, 'topology': topology}


def _basis(left, right, assumed=False):
    if left.rule is None or right.rule is None:
        return {'known': False, 'assumed': assumed, 'rule_equal': None, 'budgets_equal': None,
                'divergence': None}
    rule_equal = rule_digest(left.rule) == rule_digest(right.rule)
    left_normal = budget_normal_form(left.snapshot, left.rule)
    right_normal = budget_normal_form(right.snapshot, right.rule)
    divergence = budget_divergence(left_normal, right_normal)
    return {'known': True, 'assumed': assumed,
            'rule_equal': rule_equal,
            'rule': [rule_digest(left.rule), rule_digest(right.rule)],
            'budgets_equal': not divergence,
            'divergence': divergence}



def compare_runs(left, right, level='C2-signoff', topology_policy='require', probes=(),
                 allow_unknown_rule=False, left_plan=None, right_plan=None):
    """Compare two runs at the requested comparability level.

    `probes` are additional scenarios used to test whether an equivalence that
    holds for the approved plan is accidental (latent difference).  The probe
    set belongs in the comparison record so the claim is reproducible.
    `left_plan`/`right_plan` let two differently-named but structurally
    identical plans be compared after renaming; when omitted the two run
    scenarios must be byte-identical.
    """
    if level not in LEVELS:
        raise ValueError(f'unknown level {level}')
    if topology_policy not in TOPOLOGY_POLICIES:
        raise ValueError(f'unknown topology policy {topology_policy}')
    dimensions = {
        'document': {'equal': left.snapshot.id == right.snapshot.id,
                     'left': left.snapshot.id, 'right': right.snapshot.id},
        'planning': {'equal': planning_digest(left.snapshot) == planning_digest(right.snapshot),
                     'left': planning_digest(left.snapshot),
                     'right': planning_digest(right.snapshot)},
        'scenario': {'equal': scenario_digest(left.waves, left.pressure) ==
                               scenario_digest(right.waves, right.pressure),
                     'left': scenario_digest(left.waves, left.pressure),
                     'right': scenario_digest(right.waves, right.pressure)},
    }
    evidence = []

    if level == 'C0-document':
        return _report(level, 'identical' if dimensions['document']['equal'] else 'different-documents',
                       dimensions, evidence)
    if level == 'C1-planning':
        return _report(level, 'same-planning-content' if dimensions['planning']['equal']
                       else 'different-planning-content', dimensions, evidence)

    if not dimensions['scenario']['equal']:
        observed = admissibility_projection(left.result) == admissibility_projection(right.result)
        evidence.append('维护方案或压力变体不同；结果即使数值相同也不是同一份证据')
        return _report(level, 'not-comparable', dimensions, evidence,
                       extra={'observed_result_equal': observed})

    if left.rule is None or right.rule is None:
        if not allow_unknown_rule:
            evidence.append('档案只保存了 ruleset 标签，没有规则清单；无法判断规则内容是否相同')
            return _report(level, 'undecidable', dimensions, evidence)
        evidence.append('按调用方声明认为规则相同；该声明不是档案证据')

    signoff = _signoff(left, right, topology_policy)
    dimensions['signoff'] = signoff
    if not signoff['admissibility']:
        evidence.append('逐波预算行或阻断原因不一致，签字不可直接复用')
    if signoff['topology'] is False:
        evidence.append({'ignore': '（未比较拓扑）',
                         'zones': '替身落点区不同，签字需要区策略批准',
                         'require': '替身节点或保留集合不同，签字需要拓扑策略批准'}[topology_policy])

    probe_rows = []
    for plan in probes:
        if left.rule is None or right.rule is None:
            probe_rows.append({'plan': plan, 'admissibility_equal': None})
            continue
        a = Run.build(left.snapshot, plan, pressure=left.pressure, rule=left.rule)
        b = Run.build(right.snapshot, plan, pressure=right.pressure, rule=right.rule)
        probe_rows.append({'plan': plan,
                           'admissibility_equal': admissibility_projection(a.result) ==
                                                  admissibility_projection(b.result)})
    dimensions['probes'] = probe_rows
    latent = any(row['admissibility_equal'] is False for row in probe_rows) or \
        any(row['admissibility_equal'] is None for row in probe_rows)

    basis = _basis(left, right, assumed=allow_unknown_rule and
                   (left.rule is None or right.rule is None))
    dimensions['basis'] = basis

    course = None
    if level in ('C3-course', 'C4-justification'):
        left_trace = course_trace(left.snapshot, left.waves, left.rule)
        right_trace = course_trace(right.snapshot, right.waves, right.rule)
        course = {'equal': left_trace == right_trace,
                  'left_troughs': troughs(left_trace),
                  'right_troughs': troughs(right_trace),
                  'rows': [len(left_trace), len(right_trace)]}
        dimensions['course'] = course

    if not signoff['admissibility'] or signoff['topology'] is False:
        verdict = 'signoff-differs'
    elif latent and probes:
        verdict = 'latent'
        evidence.append('已批方案上等价，但探针方案不再等价；等价声明必须限定在该方案')
    elif not basis['known'] and not basis['assumed']:
        verdict = 'undecidable'
    elif (basis['known'] and (not basis['rule_equal'] or not basis['budgets_equal'])) or \
            (basis['assumed'] and course is not None and not course['equal']):
        verdict = 'justification-differs'
        if basis['known'] and not basis['budgets_equal']:
            points = sorted({(point['budget'], point['desired']) for point in basis['divergence']
                             if 'desired' in point})
            evidence.append(f'预算阈值函数在可达分母上不同：{points[:3]}')
        if basis['known'] and not basis['rule_equal']:
            evidence.append('规则清单摘要不同；同一字段在不同规则下含义不同')
        if basis['assumed'] and course is not None and not course['equal']:
            evidence.append('调用方声明规则相同，但回暖曲线不同；该声明与证据冲突')
    elif course is not None and not course['equal']:
        verdict = 'course-differs'
        evidence.append('签字投影相同但回暖曲线或低谷长度不同；只在审计层面可解释')
    else:
        verdict = 'equivalent'
    return _report(level, verdict, dimensions, evidence)


def _report(level, verdict, dimensions, evidence, extra=None):
    report = {'level': level, 'verdict': verdict, 'dimensions': dimensions,
              'evidence_needed': evidence}
    if extra:
        report.update(extra)
    return report
