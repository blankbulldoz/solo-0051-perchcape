"""Three-way snapshot merges: field-level auto-merge, semantic conflicts, plan impact."""
from copy import deepcopy

from . import rehearsal, scenario, snapshot
from .errors import InputError
from .fields import obj
from .snapshot import COLLECTIONS

SIDES = ('left', 'right')
MAX_PLANS = 8


def _by(kind, data):
    _, key = COLLECTIONS[kind]
    return {key(item): item for item in data[kind]}


def _side(present, value):
    return dict(present=present, value=value)


def _unit(kind, key, field, base, left, right):
    """One mergeable unit (whole object or single field) with its value on each side."""
    def pick(part):
        item = _by(kind, part.data).get(key)
        if item is None:
            return _side(False, None)
        return _side(True, item if field is None else item.get(field))
    return dict(kind=kind, key=key, field=field, base=pick(base), left=pick(left), right=pick(right))


def _conflict(kind, key, field, base, left, right, summary):
    ident = f'{kind}:{key}' if field is None else f'{kind}:{key}:{field}'
    return dict(id=ident, semantic=False, kind=kind, key=key, field=field, summary=summary,
                units=[_unit(kind, key, field, base, left, right)])


def _semantic(base, left, right, key, unit_field, field, target_kind, target_key):
    """A reference and the removal of its target, introduced by different sides."""
    units = [_unit('pods', key, unit_field, base, left, right),
             _unit(target_kind, target_key, None, base, left, right)]
    return dict(id=f'ref:pods:{key}:{field}:{target_key}', semantic=True, kind='pods', key=key,
                field=field, target=dict(kind=target_kind, key=target_key),
                summary=f'{key} 的 {field} 指向被另一方移除的 {target_key}', units=units)


def _apply_unit(unit, side, merged):
    chosen = unit[side]
    target = merged[unit['kind']]
    if not chosen['present']:
        target.pop(unit['key'], None)
    elif unit['field'] is None:
        target[unit['key']] = deepcopy(chosen['value'])
    elif unit['key'] in target:
        target[unit['key']][unit['field']] = deepcopy(chosen['value'])


def _apply(conflict, side, merged):
    for unit in conflict['units']:
        _apply_unit(unit, side, merged)


def analyze(base, left, right):
    """Merge two corrections against their parent snapshot.

    Returns (auto, conflicts, merged): the auto-applied changes, the conflicts that
    need an explicit side choice, and the merged collections with every conflict
    unit left at its base value.
    """
    auto, conflicts, merged = [], [], {}
    for kind in COLLECTIONS:
        before, left_side, right_side = (_by(kind, part.data) for part in (base, left, right))
        target = {}
        for key in sorted(before.keys() | left_side.keys() | right_side.keys()):
            b, l, r = before.get(key), left_side.get(key), right_side.get(key)
            if l == r:
                if l is not None:
                    target[key] = deepcopy(l)
                if l != b:
                    auto.append(dict(kind=kind, key=key, field=None, side='both', before=b, after=l))
            elif l == b:
                if r is not None:
                    target[key] = deepcopy(r)
                auto.append(dict(kind=kind, key=key, field=None, side='right', before=b, after=r))
            elif r == b:
                if l is not None:
                    target[key] = deepcopy(l)
                auto.append(dict(kind=kind, key=key, field=None, side='left', before=b, after=l))
            elif b is None or l is None or r is None:
                note = '双方新增内容不一致' if b is None else '一侧删除与另一侧修改冲突'
                conflicts.append(_conflict(kind, key, None, base, left, right, f'{kind} {key}：{note}'))
                if b is not None:
                    target[key] = deepcopy(b)
            else:
                item = {}
                for field in sorted(b.keys() | l.keys() | r.keys()):
                    fb, fl, fr = b.get(field), l.get(field), r.get(field)
                    if fl == fr:
                        item[field] = fl
                        if fl != fb:
                            auto.append(dict(kind=kind, key=key, field=field, side='both', before=fb, after=fl))
                    elif fl == fb:
                        item[field] = fr
                        auto.append(dict(kind=kind, key=key, field=field, side='right', before=fb, after=fr))
                    elif fr == fb:
                        item[field] = fl
                        auto.append(dict(kind=kind, key=key, field=field, side='left', before=fb, after=fl))
                    else:
                        conflicts.append(_conflict(kind, key, field, base, left, right,
                                                   f'{kind} {key} 的 {field} 双方取值不同'))
                        item[field] = fb
                target[key] = item
        merged[kind] = target
    semantics = _semantic_conflicts(base, left, right, merged, {c['id'] for c in conflicts}, auto)
    if semantics:
        # Entangled changes are not auto-applied: they wait for an explicit side choice.
        for conflict in semantics:
            _apply(conflict, 'base', merged)
        dropped = {(unit['kind'], unit['key'], unit['field']) for c in semantics for unit in c['units']}
        auto = [change for change in auto
                if (change['kind'], change['key'], change['field']) not in dropped]
        conflicts.extend(semantics)
    return auto, conflicts, merged


def _semantic_conflicts(base, left, right, merged, taken, auto):
    """Dangling references in the merged candidate that field-level merge cannot see."""
    applied = {(change['kind'], change['key'], change['field']) for change in auto}
    conflicts = []
    for key in sorted(merged['pods']):
        pod = merged['pods'][key]
        refs = [('node', pod['node'], 'nodes', pod['node'])]
        if pod['owner']:
            refs.append(('owner', pod['owner'], 'workloads', f"{pod['namespace']}/{pod['owner']}"))
        refs.extend(('volumes', name, 'volumes', f"{pod['namespace']}/{name}") for name in pod['volumes'])
        for field, _, target_kind, target_key in refs:
            if target_key in merged[target_kind]:
                continue
            if taken & {f'pods:{key}', f'pods:{key}:{field}', f'{target_kind}:{target_key}'}:
                continue
            if ('pods', key, None) in applied:
                unit_field = None
            elif ('pods', key, field) in applied:
                unit_field = field
            else:
                continue
            if (target_kind, target_key, None) not in applied:
                continue
            conflicts.append(_semantic(base, left, right, key, unit_field, field, target_kind, target_key))
    return conflicts


def _label(base):
    return f"{base.data['label']} · 合并"[:200]


def _data(label, merged):
    return {'schema': 1, 'label': label,
            **{kind: [merged[kind][key] for key in sorted(merged[kind])] for kind in COLLECTIONS}}


def _read(label, merged):
    try:
        return snapshot.read(_data(label, merged)), []
    except InputError as exc:
        return None, [str(exc)]


def _resolutions(conflicts, raw):
    chosen = obj(raw, '合并取舍')
    known = {c['id'] for c in conflicts}
    unknown = sorted(set(chosen) - known)
    if unknown:
        raise InputError(f'未知合并冲突 {"、".join(unknown)}')
    missing = sorted(known - set(chosen))
    if missing:
        raise InputError(f'合并冲突待取舍 {"、".join(missing)}')
    for side in chosen.values():
        if side not in SIDES:
            raise InputError('合并取舍必须是 left 或 right')
    return {key: chosen[key] for key in sorted(chosen)}


def build(base, left, right, resolutions):
    """Apply confirmed side choices and return (merged Snapshot, sorted resolutions)."""
    _, conflicts, merged = analyze(base, left, right)
    chosen = _resolutions(conflicts, resolutions)
    for conflict in conflicts:
        _apply(conflict, chosen[conflict['id']], merged)
    return snapshot.read(_data(_label(base), merged)), chosen


def _summarize(result):
    return dict(status=result['status'], end_minute=result['end_minute'], drained=result['drained'],
                waves=[dict(index=wave['index'], status=wave['status'],
                            blocker=(wave.get('blocker') or {}).get('code')) for wave in result['waves']])


def _recorded(plan):
    return _summarize(plan['recorded']) if plan.get('recorded') else None


def _delta(recorded, outcome):
    if not recorded or 'waves' not in outcome:
        return outcome
    before = {wave['index']: (wave['status'], wave['blocker']) for wave in recorded['waves']}
    changed = [dict(index=wave['index'], before=before.get(wave['index'], (None, None))[0],
                    after=wave['status'], blocker=wave['blocker'])
               for wave in outcome['waves']
               if (wave['status'], wave['blocker']) != before.get(wave['index'], (None, None))]
    return outcome | dict(changed=changed)


def _outcome(part, plan, problems=()):
    if part is None:
        return dict(status='invalid', error=problems[0] if problems else '合并结果不合法')
    try:
        waves = scenario.read(dict(waves=plan['waves']), part)
        stress = scenario.pressure(plan['pressure'], part)
    except InputError as exc:
        return dict(status='unusable', error=str(exc))
    return _summarize(rehearsal.simulate(part, waves, stress))


def _impact(conflict, merged, label, plans):
    """Wave impact of adopting each side of one conflict, everything else unchanged."""
    sides = {}
    for side in SIDES:
        candidate = deepcopy(merged)
        _apply(conflict, side, candidate)
        part, problems = _read(label, candidate)
        entry = dict(valid=part is not None)
        if problems:
            entry['problems'] = problems
        else:
            entry['plans'] = {plan['id']: _delta(_recorded(plan), _outcome(part, plan)) for plan in plans}
        sides[side] = entry
    return sides


def preview(base, left, right, plans):
    """Read-only merge preview: auto changes, conflicts, and per-plan wave impact."""
    auto, conflicts, merged = analyze(base, left, right)
    label = _label(base)
    candidate, problems = _read(label, merged)
    rows = []
    for plan in plans:
        recorded = _recorded(plan)
        outcomes = {name: _delta(recorded, _outcome(part, plan))
                    for name, part in (('base', base), ('left', left), ('right', right))}
        outcomes['merged'] = _delta(recorded, _outcome(candidate, plan, problems))
        rows.append(dict(id=plan['id'], snapshot=plan['snapshot'], waves=plan['waves'],
                         pressure=plan['pressure'], recorded=recorded, outcomes=outcomes))
    return dict(base=base.id, left=left.id, right=right.id, label=label, auto=auto,
                conflicts=[c | dict(impact=_impact(c, merged, label, plans)) for c in conflicts],
                merged=dict(valid=candidate is not None, problems=problems), plans=rows)
