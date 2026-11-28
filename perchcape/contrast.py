"""Contrast an archived rehearsal with current rules and an optional newer snapshot.

The archived record stays the anchor: it keeps the inputs and the result frozen
when the rehearsal ran.  A contrast fills a 2×2 of rules × snapshots:

======================  =========================  =========================
                        archived snapshot          newer snapshot (optional)
======================  =========================  =========================
archived rules          the recorded result        control cell
target rules (current)  current-on-original        current-on-new
======================  =========================  =========================

The two paired differences ``rules only`` and ``input only`` keep the causes
apart even when a reviewer swaps both at once.  The report names the earliest
signal that moved and attributes it to the first rule change or input fact that
can reproduce it.

When the archived ruleset can no longer be executed (its simulator is not
published), the control cell is unavailable.  The report then says which
conclusions remain provable — the recorded result, target rules on the original
snapshot, target rules on the newer snapshot, and input facts under the target
rules — and which do not.
"""
from copy import deepcopy

from . import RULESET, difference, rehearsal, rules, snapshot
from .canonical import encode
from .errors import InputError
from .snapshot import COLLECTIONS

MAX_PROBES = 64
PROBE_ERRORS = (InputError, KeyError, TypeError, IndexError, AttributeError)


def _canonical(value):
    return encode(value)


def _brief(signal):
    if signal is None:
        return None
    return dict(order=signal['order'], wave=signal['wave'], slot=signal['slot'], label=signal['label'],
                before=signal['left'], after=signal['right'])


def _compact_blocker(blocker):
    if not blocker:
        return blocker
    return {key: value for key, value in blocker.items() if key != 'candidates'}


def trace(result):
    """Flatten a result into ordered signals, earliest wave first.

    The ruleset identifier is excluded: it names which rules ran, not what they
    concluded.
    """
    signals = []

    def add(wave, slot, label, value):
        signals.append(dict(order=len(signals), wave=wave, slot=slot, label=label, value=value))

    for wave in result.get('waves', []):
        index = wave.get('index')
        prefix = f'第 {index} 波'
        add(index, 'nodes', f'{prefix} · 目标', wave.get('nodes'))
        add(index, 'status', f'{prefix} · 状态', wave.get('status'))
        if wave.get('minute') is None:
            continue
        add(index, 'minute', f'{prefix} · 开始分钟', wave.get('minute'))
        add(index, 'wait', f'{prefix} · 等待分钟', wave.get('wait'))
        add(index, 'blocker', f'{prefix} · 阻断', _compact_blocker(wave.get('blocker')))
        for move in sorted(wave.get('moves') or [], key=lambda item: item.get('pod', '')):
            pod = move.get('pod')
            add(index, f'move/{pod}/to', f'{prefix} · {pod} 落点', move.get('to_node'))
            add(index, f'move/{pod}/from', f'{prefix} · {pod} 原节点', move.get('from_node'))
            add(index, f'move/{pod}/ready', f'{prefix} · {pod} 就绪分钟', move.get('ready_at'))
            add(index, f'move/{pod}/generation', f'{prefix} · {pod} 替身代次', move.get('generation'))
        add(index, 'retained', f'{prefix} · 原机保留', wave.get('retained'))
        add(index, 'recovered', f'{prefix} · 回暖事件', wave.get('recovered'))
        add(index, 'pending', f'{prefix} · 待回暖', wave.get('pending'))
        for row in sorted(wave.get('budgets') or [], key=lambda item: item.get('budget', '')):
            name = row.get('budget')
            for field in ('allowed', 'ready', 'after', 'minimum', 'lost', 'affected', 'desired'):
                add(index, f'budget/{name}/{field}', f'{prefix} · 预算 {name} · {field}', row.get(field))
    add('end', 'status', '结束 · 总状态', result.get('status'))
    add('end', 'drained', '结束 · 已撤离节点', result.get('drained'))
    add('end', 'end_minute', '结束 · 末分钟', result.get('end_minute'))
    add('end', 'pending', '结束 · 待回暖', result.get('pending'))
    for row in sorted(result.get('availability') or [], key=lambda item: item.get('budget', '')):
        name = row.get('budget')
        for field in ('allowed', 'ready', 'after', 'minimum', 'lost', 'affected', 'desired'):
            add('end', f'availability/{name}/{field}', f'结束 · 预算 {name} · {field}', row.get(field))
    return signals


def first_difference(left, right):
    """Return the earliest signal whose value differs between two results."""
    if right is None:
        return None
    left_signals, right_signals = trace(left), trace(right)
    for position, before in enumerate(left_signals):
        after = right_signals[position] if position < len(right_signals) else None
        if after is None or before['slot'] != after['slot'] or _canonical(before['value']) != _canonical(after['value']):
            same_slot = after is not None and before['slot'] == after['slot']
            return dict(order=before['order'], wave=before['wave'], slot=before['slot'],
                        label=before['label'], left=before['value'], right=after['value'] if same_slot else None)
    for position in range(len(left_signals), len(right_signals)):
        after = right_signals[position]
        return dict(order=after['order'], wave=after['wave'], slot=after['slot'],
                    label=after['label'], left=None, right=after['value'])
    return None


def _same_signal(left, right):
    return bool(left and right and left['order'] == right['order'] and left['slot'] == right['slot'])


def equivalent(left, right):
    """Compare conclusions while ignoring the ruleset label carried in results."""
    if left is None or right is None:
        return False
    strip = lambda result: {key: value for key, value in result.items() if key != 'ruleset'}
    return strip(left) == strip(right)


def _leaves(field, before, after):
    """Split a changed field into leaf facts; nested dicts are walked by path.

    Leaves that did not actually change are dropped, so a change to one capacity
    dimension does not produce facts for the other dimensions.
    """
    if isinstance(before, dict) and isinstance(after, dict):
        result = []
        for key in sorted(set(before) | set(after)):
            result.extend(_leaves(f'{field}.{key}', before.get(key), after.get(key)))
        return result
    if _canonical(before) == _canonical(after):
        return []
    return [(field, before, after)]


def changed_facts(base, new):
    """Input facts that differ between two normalized snapshots, in stable order."""
    facts, summary = [], []
    changes = difference.compare(base, new)['changes']
    for kind in COLLECTIONS:
        for entry in changes[kind]:
            summary.append(dict(collection=kind, key=entry['key'], status=entry['status'],
                                fields=sorted(entry.get('fields', {}).keys())))
            if entry['status'] in ('added', 'removed'):
                facts.append(dict(collection=kind, key=entry['key'], field='*', change=entry['status'],
                                  before=entry.get('before'), after=entry.get('after')))
                continue
            for field in sorted(entry.get('fields', {})):
                before, after = entry['fields'][field]
                for path, old, new_value in _leaves(field, before, after):
                    facts.append(dict(collection=kind, key=entry['key'], field=path, change='changed',
                                      before=old, after=new_value))
    return facts, summary


def _locate(records, kind, key):
    record_key = COLLECTIONS[kind][1]
    return next((position for position, record in enumerate(records) if record_key(record) == key), None)


def _apply(data, fact):
    records = data[fact['collection']]
    if fact['change'] == 'added':
        records.append(deepcopy(fact['after']))
        return
    position = _locate(records, fact['collection'], fact['key'])
    if position is None:
        raise InputError('输入事实已不在原快照中')
    if fact['change'] == 'removed':
        del records[position]
        return
    target = records[position]
    path = fact['field'].split('.')
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = deepcopy(fact['after'])


def _apply_all(base, facts):
    data = deepcopy(base.data)
    for fact in facts:
        _apply(data, fact)
    return snapshot.read(data)


def _simulate(value, waves, stress, ruleset):
    return rehearsal.simulate(value, waves, stress, ruleset)


def _fact_view(fact):
    return {field: fact.get(field) for field in
            ('collection', 'key', 'field', 'change', 'before', 'after')}


def _rule_attribution(archived_ruleset, target, base, waves, stress, original, current):
    archived = rules.get(archived_ruleset)
    relation = rules.lineage(archived_ruleset, target.id)
    if archived is None and archived_ruleset is None:
        part = dict(archived=None, target=target.id, changed=None, first_difference=None,
                    known_changes=[], causes=[], first_change=None, status='unknown-version',
                    note='档案未记录规则版本，无法确认它是否使用当前规则。')
        return part
    actual = first_difference(original, current)
    part = dict(archived=archived_ruleset, target=target.id, changed=actual is not None,
                first_difference=_brief(actual),
                known_changes=rules.describe(relation['changes']) if relation else [],
                causes=[], first_change=None, status='unknown', note=None)
    if archived is None:
        part.update(status='unknown-version', note='档案引用的规则版本不在当前登记表中，无法确认规则差异。')
        return part
    if archived_ruleset == target.id:
        part.update(status='equivalent', note='原记录与目标使用同一规则版本，规则维度没有变化。')
        return part
    if relation is None:
        part.update(status='unknown-lineage', note='两个规则版本之间没有可确认的演进关系。')
        return part
    if actual is None:
        part.update(status='unchanged', note='目标规则在原输入上的结论与原记录一致，规则维度无需归因。')
        return part
    if not relation['exhaustive']:
        part.update(status='unavailable',
                    note='原规则版本的模拟器未随当前服务发布，或演进路径含已退役版本；'
                         '可以确认结论不同，但不能单独隔离是哪条规则造成的。')
        return part
    if not relation['changes']:
        part.update(status='equivalent', note='两个规则版本之间没有已登记的规则变化。')
        return part

    entries, applied = [], []
    for change in relation['changes']:
        alone = _brief(first_difference(original, _simulate(
            base, waves, stress, rules.derive(archived, [change]))))
        applied.append(change)
        stacked = _brief(first_difference(original, _simulate(
            base, waves, stress, rules.derive(archived, applied))))
        entries.append(dict(id=change.id, label=change.label, kind=change.kind,
                            alone=alone, alone_changes=alone is not None,
                            cumulative=stacked,
                            alone_matches_actual=_same_signal(alone, _brief(actual)),
                            cumulative_matches_actual=_same_signal(stacked, _brief(actual))))
    part['causes'] = entries

    matched = [entry for entry in entries if entry['alone_matches_actual']]
    if matched:
        chosen = matched[0]
        part.update(status='attributed', first_change=dict(id=chosen['id'], label=chosen['label'],
                                                          kind=chosen['kind']))
        return part
    cumulative = [entry for entry in entries if entry['cumulative_matches_actual']]
    if cumulative:
        chosen = cumulative[0]
        part.update(status='combined', first_change=dict(id=chosen['id'], label=chosen['label'],
                                                         kind=chosen['kind']),
                    note='累积执行可以复现最早偏离，但没有任何单个规则变化能独立解释它。')
    elif any(entry['alone_changes'] for entry in entries):
        part.update(status='combined', note='规则变化会移动不同的信号，最早偏离由多条规则共同造成。')
    else:
        part.update(status='unattributed', note='最早偏离无法由已登记的规则变化解释。')
    return part


def _input_attribution(archived, target, base, new, waves, stress, original, current, drift, control):
    if new is None:
        return dict(requested=False, status='not-requested', changed=False, basis=None,
                    first_difference=None, facts=[], changes=[], truncated=False,
                    first_fact=None, note=None)
    facts, summary = changed_facts(base, new)
    if archived is not None and archived.executable and control is not None:
        basis, basis_rules, left, right = 'archived', archived, original, control
    else:
        basis, basis_rules, left, right = 'target', target, current, drift
    actual = first_difference(left, right)
    part = dict(requested=True, status='unchanged', changed=actual is not None, basis=basis,
                first_difference=_brief(actual), facts=[], changes=summary,
                truncated=len(facts) > MAX_PROBES, first_fact=None, note=None)
    if not facts:
        part.update(status='identical', note='新快照与原始快照的规范化内容一致。')
        return part
    if actual is None:
        part['facts'] = [dict(fact, usable=None, reason=None, alone=None, cumulative=None)
                         for fact in facts]
        part['note'] = '新快照改变了输入事实，但没有改变这次预演。'
        return part

    entries, applied = [], []
    for fact in facts[:MAX_PROBES]:
        try:
            alone = _brief(first_difference(left, _simulate(_apply_all(base, [fact]), waves, stress,
                                                            basis_rules)))
            applied.append(fact)
            stacked = _brief(first_difference(left, _simulate(_apply_all(base, applied), waves, stress,
                                                              basis_rules)))
            entries.append(dict(fact, usable=True, reason=None, alone=alone, cumulative=stacked,
                                alone_matches_actual=_same_signal(alone, _brief(actual)),
                                cumulative_matches_actual=_same_signal(stacked, _brief(actual))))
        except PROBE_ERRORS as exc:
            entries.append(dict(fact, usable=False, reason=str(exc), alone=None, cumulative=None,
                                alone_matches_actual=False, cumulative_matches_actual=False))
    part['facts'] = entries

    matched = [entry for entry in entries if entry['alone_matches_actual']]
    if matched:
        part.update(status='attributed', first_fact=_fact_view(matched[0]))
        return part
    cumulative = [entry for entry in entries if entry['cumulative_matches_actual']]
    if cumulative:
        part.update(status='combined', first_fact=_fact_view(cumulative[0]),
                    note='累积应用可以复现最早偏离，但没有任何单个输入事实能独立解释它。')
    elif any(entry['alone'] is not None for entry in entries):
        part.update(status='combined', note='输入事实会移动不同的信号，最早偏离由多条输入变化共同造成。')
    elif part['truncated']:
        part.update(status='unattributed',
                    note=f'输入事实超过 {MAX_PROBES} 项，本次只探测了前 {MAX_PROBES} 项，未找到可解释的最早偏离。')
    else:
        part.update(status='unattributed', note='最早偏离无法由新快照中的单个输入事实解释。')
    return part


def _earliest(observed, rule_part, input_part):
    """Identify the earliest deviating signal and which dimension explains it."""
    if observed is None:
        return None
    observed_brief = _brief(observed)
    dimensions = []
    if rule_part['first_difference'] is not None and _same_signal(rule_part['first_difference'], observed_brief):
        dimensions.append(dict(
            dimension='rule', status=rule_part['status'], signal=rule_part['first_difference'],
            rule_change=rule_part['first_change'],
            changes=rule_part['causes'] or rule_part['known_changes']))
    if input_part['first_difference'] is not None and _same_signal(input_part['first_difference'], observed_brief):
        dimensions.append(dict(
            dimension='input', status=input_part['status'], signal=input_part['first_difference'],
            input_fact=input_part['first_fact'],
            facts=[_fact_view(item) for item in input_part['facts']]))

    result = dict(order=observed['order'], wave=observed['wave'], signal=observed_brief,
                  dimensions=dimensions, status='attributed', note=None)
    if dimensions:
        unresolved = [item for item in dimensions if item['status'] in
                      ('unavailable', 'unknown-version', 'unknown-lineage', 'unattributed')]
        if unresolved:
            result.update(status='partial',
                          note='最早偏离可定位，但原规则版本不可执行，不能在原规则内隔离出具体规则变化。')
        return result

    if rule_part['status'] in ('unavailable', 'unknown-version', 'unknown-lineage'):
        result.update(status='rule-unavailable',
                      note='最早偏离与原记录的规则版本有关，但该版本无法在线执行，不能隔离具体规则。')
        return result
    effects = [item['first_difference']['order'] for item in (rule_part, input_part)
               if item['first_difference'] is not None]
    if effects and observed['order'] < min(effects):
        result.update(status='interaction', note='同时更换规则与快照后的最早偏离早于任一单独维度。')
    elif effects:
        result.update(status='mixed', note='最早偏离与控制格中的信号位置不同，无法干净分割。')
    else:
        result.update(status='unattributed', note='没有可归因的规则变化或输入事实。')
    return result


def _effects(original, current, drift, control, archived_ruleset, target, original_snapshot, new_snapshot):
    """Paired differences that isolate one dimension at a time."""
    rule_only = _brief(first_difference(original, current))
    input_under_archived = _brief(first_difference(original, control)) if control is not None else None
    rule_on_new = _brief(first_difference(control, drift)) if control is not None and drift is not None else None
    input_under_target = _brief(first_difference(current, drift)) if drift is not None else None
    return [
        dict(id='rules-original-snapshot', label='只换规则 · 原快照', available=True,
             ruleset=[archived_ruleset, target], snapshot=[original_snapshot, original_snapshot],
             difference=rule_only, reason=None),
        dict(id='input-original-rules', label='只换输入 · 原规则', available=control is not None,
             ruleset=[archived_ruleset, archived_ruleset], snapshot=[original_snapshot, new_snapshot],
             difference=input_under_archived,
             reason=None if control is not None else
             ('未提供新快照' if new_snapshot is None else '原规则版本不可在线执行，控制格不可用')),
        dict(id='rules-new-snapshot', label='只换规则 · 新快照', available=control is not None and drift is not None,
             ruleset=[archived_ruleset, target], snapshot=[new_snapshot, new_snapshot],
             difference=rule_on_new,
             reason=None if control is not None and drift is not None else
             ('未提供新快照' if drift is None else '原规则版本不可在线执行，控制格不可用')),
        dict(id='input-current-rules', label='只换输入 · 当前规则', available=drift is not None,
             ruleset=[target, target], snapshot=[original_snapshot, new_snapshot],
             difference=input_under_target,
             reason=None if drift is not None else '未提供新快照'),
    ]


def _cross_checks(original, current, drift, control, effects):
    return dict(
        rule_on_original=effects[0]['difference'],
        input_under_current=effects[3]['difference'],
        rule_on_new=effects[2]['difference'],
        input_under_original=effects[1]['difference'],
        control_available=control is not None,
    )


def _proofs(archived_ruleset, target, original, current, drift, control, rule_part, input_part, earliest):
    archived = rules.get(archived_ruleset)
    executable = bool(archived and archived.executable)
    proofs = [
        dict(id='recorded-conclusion', provable=True,
             statement=f'档案冻结的原结论为 {original.get("status")}，内容摘要校验通过。'),
        dict(id='original-replay', provable=executable,
             statement='原规则版本可在线执行，原输入可以按原规则复算。' if executable else
             '原规则版本的模拟器未随当前服务发布，不能在线复算原结论。'),
        dict(id='current-on-original', provable=True,
             statement=f'当前规则 {target.id} 在原始输入上的结论为 {current.get("status")}，'
                       f'与原记录{"一致" if equivalent(current, original) else "不一致"}。'),
    ]
    if drift is not None:
        proofs.append(dict(id='current-on-new', provable=True,
                           statement=f'当前规则在新快照上的结论为 {drift.get("status")}。'))
        proofs.append(dict(id='original-on-new', provable=control is not None,
                           statement=f'原规则在新快照上的结论为 {control.get("status")}。' if control is not None else
                           '原规则版本不可在线执行，新快照在原始规则下的结论不可证。'))
        basis = '原规则' if input_part['basis'] == 'archived' else '当前规则'
        status = input_part['status']
        if status == 'identical':
            proofs.append(dict(id='input-attribution', provable=True,
                               statement='新快照与原始快照的规范化内容一致。'))
        elif status == 'unchanged':
            proofs.append(dict(id='input-attribution', provable=True,
                               statement=f'新快照改变了输入事实，但在{basis}下没有改变预演结论。'))
        else:
            provable = status in ('attributed', 'combined')
            proofs.append(dict(id='input-attribution', provable=provable,
                               statement=f'新快照造成的差异在{basis}下可以归因到具体输入事实。' if provable else
                               f'新快照造成的差异在{basis}下无法归因到具体输入事实。'))
    if rule_part['changed']:
        proofs.append(dict(id='rule-attribution', provable=rule_part['status'] == 'attributed',
                           statement='规则造成的差异可以归因到具体规则变化。' if rule_part['status'] == 'attributed'
                           else '规则造成的差异不能单独归因到某一条规则变化。'))
    else:
        proofs.append(dict(id='rule-attribution', provable=True,
                           statement='原记录与目标规则的结论一致，没有规则差异需要归因。'))
    if earliest is not None:
        labels = '、'.join(item['dimension'] for item in earliest['dimensions']) or '无'
        proofs.append(dict(id='earliest-deviation',
                           provable=earliest['status'] in ('attributed', 'partial'),
                           statement=earliest['note'] or
                           f'最早偏离信号为 {earliest["signal"]["label"]}，已由{labels}维度解释。'))
    return proofs


def _cell(identifier, ruleset, snapshot_key, available, result, reason=None):
    return dict(id=identifier, ruleset=ruleset, snapshot=snapshot_key, available=available,
                reason=reason, result=result)


def _summary(earliest, rule_part, input_part, effects, cancelled):
    lines = []
    if earliest is None:
        lines.append('对照后的结论与原记录一致，没有最早偏离。')
        if cancelled:
            lines.append('规则与输入的单独作用互相抵消，最终结论未变。')
    else:
        signal = earliest['signal']
        lines.append(f'最早偏离：{signal["label"]} · {signal["before"]!r} → {signal["after"]!r}')
        for item in earliest['dimensions']:
            if item['dimension'] == 'rule' and item.get('rule_change'):
                lines.append(f'规则原因：{item["rule_change"]["label"]}（{item["rule_change"]["id"]}）')
            elif item['dimension'] == 'input' and item.get('input_fact'):
                fact = item['input_fact']
                lines.append(f'输入原因：{fact["collection"]}/{fact["key"]} · {fact["field"]} '
                             f'{fact["before"]!r} → {fact["after"]!r}')
            elif item['dimension'] == 'rule':
                lines.append('规则原因：原规则版本不可执行，不能隔离具体规则变化。')
            else:
                lines.append(f'输入原因：{item["status"]}。')
        if not earliest['dimensions']:
            lines.append(earliest['note'] or '最早偏离无法归因。')
    if rule_part['status'] == 'unavailable' and earliest is not None:
        lines.append('规则版本对照：原规则版本不可在线执行，仅能确认结论不同。')
    for effect in effects:
        if effect['available'] or effect['reason'] == '未提供新快照':
            continue
        lines.append(f'{effect["label"]}：不可用（{effect["reason"]}）')
    return lines


def contrast(archive, key, snapshot_key=None, ruleset_id=None):
    record = archive.get(key)
    inputs = record['inputs']
    archived_ruleset = inputs.get('ruleset')
    target_id = ruleset_id or RULESET
    target = rules.get(target_id)
    if target is None or not target.executable:
        raise InputError(f'规则版本 {target_id} 不存在或不能在线执行')
    base = archive.input(inputs['snapshot'])
    new = archive.input(snapshot_key) if snapshot_key else None
    original = record['result']
    waves, stress = inputs['waves'], inputs['pressure']
    current = _simulate(base, waves, stress, target)
    drift = _simulate(new, waves, stress, target) if new is not None else None

    archived = rules.get(archived_ruleset)
    control = None
    if new is not None and archived is not None and archived.executable:
        control = _simulate(new, waves, stress, archived)

    rule_part = _rule_attribution(archived_ruleset, target, base, waves, stress, original, current)
    input_part = _input_attribution(archived, target, base, new, waves, stress,
                                    original, current, drift, control)
    effects = _effects(original, current, drift, control, archived_ruleset, target.id,
                       inputs['snapshot'], new.id if new is not None else None)

    observed = None if rule_part['status'] == 'unknown-version' and rule_part['changed'] is None \
        else first_difference(original, drift if drift is not None else current)
    earliest = _earliest(observed, rule_part, input_part)
    cancelled = observed is None and (
        rule_part['first_difference'] is not None or input_part['first_difference'] is not None)

    new_id = new.id if new is not None else None
    cells = [
        _cell('original', archived_ruleset, inputs['snapshot'], True, original),
        _cell('current-on-original', target.id, inputs['snapshot'], True, current),
        _cell('current-on-new', target.id, new_id, drift is not None, drift,
              None if drift is not None else '未提供新快照'),
        _cell('original-on-new', archived_ruleset, new_id, control is not None, control,
              None if control is not None else
              ('未提供新快照' if new is None else
               '原规则版本不可在线执行，无法计算原规则 × 新快照')),
    ]

    return dict(
        record=key,
        archived=dict(ruleset=archived_ruleset, ruleset_label=archived.label if archived else None,
                      ruleset_executable=bool(archived and archived.executable),
                      snapshot=inputs['snapshot'], snapshot_label=base.data.get('label')),
        target=dict(ruleset=target.id, ruleset_label=target.label),
        cells=cells,
        effects=effects,
        earliest=earliest,
        cancelled=cancelled,
        dimensions=dict(rule=rule_part, input=input_part),
        cross_checks=_cross_checks(original, current, drift, control, effects),
        proofs=_proofs(archived_ruleset, target, original, current, drift, control,
                       rule_part, input_part, earliest),
        summary=_summary(earliest, rule_part, input_part, effects, cancelled),
    )
