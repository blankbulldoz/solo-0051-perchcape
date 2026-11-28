"""Reconcile approved rehearsal evidence against post-maintenance snapshots.

Conclusions are split into four evidence levels:

* ``confirmed``        – the claim is directly supported by observed snapshots;
* ``deviations``       – an observed fact contradicts the rehearsal prediction;
* ``possible``         – the action may have happened, but no sample proves it;
* ``missing_evidence`` – the question cannot be answered from the samples.

Two samples never prove what happened between them, and a healthy final state
never proves that a maintenance budget held throughout the window.
"""
from . import RULESET, observations
from .availability import check
from .budget_policy import matches
from .canonical import fingerprint
from .errors import InputError
from .identity import scoped
from .state import State


def _entry(kind, claim, evidence, detail=None):
    result = {'kind': kind, 'claim': claim, 'evidence': sorted(evidence)}
    if detail:
        result['detail'] = detail
    return result


def _pods(snapshot):
    return {scoped(pod): pod for pod in snapshot.data['pods']}


def _gaps(samples, end_minute, windows):
    """List every interval with no observation, including the two open ends."""
    points = [sample['minute'] for sample in samples]
    spans = []
    if not points or points[0] > 0:
        spans.append((0, points[0] if points else end_minute, 'before-first-sample'))
    spans += [(points[i], points[i + 1], 'between-samples') for i in range(len(points) - 1)]
    if not points or points[-1] < end_minute:
        start = points[-1] if points else 0
        spans.append((start, end_minute, 'after-last-sample'))
    rows = []
    for start, end, phase in spans:
        risky = end > start and any(w['from_minute'] < end and w['to_minute'] > start for w in windows)
        rows.append({'from_minute': start, 'to_minute': end,
                     'span_minutes': end - start, 'phase': phase, 'risk_window': risky})
    return rows


def _risk_windows(result):
    """Minute intervals in which evicted ready replicas reduced availability."""
    windows = []
    for wave in result['waves']:
        if wave['status'] != 'completed':
            continue
        start = wave['minute']
        for move in wave['moves']:
            windows.append({'wave': wave['index'], 'pod': move['pod'],
                            'from_minute': start, 'to_minute': move['ready_at']})
    return windows


def _expected_moves(result):
    rows = []
    for wave in result['waves']:
        if wave['status'] != 'completed':
            continue
        for move in wave['moves']:
            rows.append({**move, 'wave': wave['index']})
    return rows


def _retained(result):
    rows = []
    for wave in result['waves']:
        if wave['status'] != 'completed':
            continue
        for key in wave['retained']:
            rows.append({'wave': wave['index'], 'pod': key, 'node': wave['nodes'][0] if wave['nodes'] else None})
    return rows


def evaluate(record, base, samples):
    """samples: list of {minute, snapshot(Snapshot), id, timestamp, note}."""
    result = record['result']
    baseline_pods = _pods(base)
    # The frozen rehearsal input is the t=0 baseline observation.
    baseline_sight = (0, base.id, baseline_pods)
    sample_rows = [{'minute': s['minute'], 'snapshot': s['id'], 'timestamp': s.get('timestamp'),
                    'note': s.get('note', '')} for s in samples]
    sample_pods = [baseline_sight] + [(s['minute'], s['id'], _pods(s['snapshot'])) for s in samples]
    evidence = {base.id} | {s['id'] for s in samples}

    confirmed, deviations, possible, missing = [], [], [], []

    # ---- object-level drift versus the frozen rehearsal input --------------
    # Planned moves and retained pods get their own move-scoped checks below.
    planned_pods = {move['pod'] for move in _expected_moves(result)}
    planned_pods |= {row['pod'] for row in _retained(result)}
    base_id = base.id
    for _, sid, pods in sample_pods:
        for key in sorted(set(baseline_pods) | set(pods)):
            if key in planned_pods:
                continue
            before, after = baseline_pods.get(key), pods.get(key)
            if before == after:
                continue
            if before is None:
                deviations.append(_entry('object_added', f'{key} 不在预演输入中，实际新增', {sid},
                                         {'snapshot': sid}))
            elif after is None:
                deviations.append(_entry('object_removed', f'{key} 在实际采样中消失', {sid},
                                         {'snapshot': sid}))
            elif before['uid'] != after['uid']:
                deviations.append(_entry('same_name_replaced',
                                         f'{key} 同名实例被替换：UID {before["uid"]} → {after["uid"]}',
                                         {base_id, sid}, {'snapshot': sid, 'before_uid': before['uid'],
                                                          'after_uid': after['uid']}))
            else:
                fields = {k: [before.get(k), after.get(k)] for k in sorted(before | after)
                          if before.get(k) != after.get(k)}
                deviations.append(_entry('object_changed', f'{key} 实质字段变化', {base_id, sid},
                                         {'snapshot': sid, 'fields': fields}))

    # ---- every planned move -------------------------------------------------
    for move in _expected_moves(result):
        key, source, dest = move['pod'], move['from_node'], move['to_node']
        origin = baseline_pods.get(key)
        claim = f'{key} 按波次 {move["wave"]} 从 {source} 迁至 {dest}'
        if origin is None:
            missing.append(_entry('move_baseline_missing', claim, evidence,
                                  {'reason': '预演输入中找不到该 Pod'}))
            continue
        uid = origin['uid']
        source_sight = [(m, sid) for m, sid, pods in sample_pods
                        if pods.get(key, {}).get('uid') == uid and pods[key]['node'] == source]
        dest_sight = [(m, sid) for m, sid, pods in sample_pods
                      if pods.get(key, {}).get('uid') == uid and pods[key]['node'] == dest]
        other_sight = [(m, sid, pods[key]['node']) for m, sid, pods in sample_pods
                       if pods.get(key, {}).get('uid') == uid
                       and pods[key]['node'] not in (source, dest)]
        if other_sight:
            minute, sid, node = other_sight[0]
            deviations.append(_entry('move_unexpected_node', f'{claim}，但同一实例出现在第三个节点',
                                     {sid}, {'snapshot': sid, 'minute': minute, 'node': node}))
        replacement = [(m, sid, pods[key]) for m, sid, pods in sample_pods
                       if key in pods and pods[key]['uid'] != uid]
        if replacement:
            minute, sid, pod = replacement[0]
            deviations.append(_entry('same_name_replaced',
                                     f'{key} 预期实例 {uid} 被同名实例 {pod["uid"]} 占用，滚动替换无法对账',
                                     {base_id, sid}, {'snapshot': sid, 'minute': minute,
                                                      'expected_uid': uid, 'actual_uid': pod['uid'],
                                                      'node': pod['node']}))
        proven = bool(source_sight and dest_sight and source_sight[0][0] < dest_sight[0][0])
        used_evidence = {sid for _, sid in source_sight + dest_sight}
        if proven:
            confirmed.append(_entry('move_confirmed', claim, used_evidence | {base_id},
                                    {'from_minute': source_sight[0][0], 'to_minute': dest_sight[0][0]}))
            ready_minute, ready_sid = next(((m, sid) for m, sid, pods in sample_pods
                                            if pods.get(key, {}).get('uid') == uid
                                            and pods[key]['node'] == dest and pods[key]['ready']), (None, None))
            if ready_minute is not None:
                confirmed.append(_entry('ready_observed',
                                        f'{key} 的替身于第 {ready_minute} 分钟在 {dest} 就绪',
                                        {ready_sid}, {'snapshot': ready_sid, 'minute': ready_minute}))
                if ready_minute > move['ready_at']:
                    deviations.append(_entry('ready_late',
                                             f'{key} 第 {ready_minute} 分钟才就绪，晚于预演的第 {move["ready_at"]} 分钟',
                                             {ready_sid}, {'snapshot': ready_sid,
                                                           'predicted_minute': move['ready_at'],
                                                           'actual_minute': ready_minute}))
                elif ready_minute < move['ready_at']:
                    deviations.append(_entry('ready_early',
                                             f'{key} 第 {ready_minute} 分钟已就绪，早于预演的第 {move["ready_at"]} 分钟',
                                             {ready_sid}, {'snapshot': ready_sid,
                                                           'predicted_minute': move['ready_at'],
                                                           'actual_minute': ready_minute}))
        else:
            possible.append(_entry('move_possible', claim + '（采样未捕获同一 UID 的源→目过渡）',
                                   used_evidence | evidence,
                                   {'reason': '两个采样之间没有中间过程，同名实例可能是另一实例'}))

    # ---- retained DaemonSet / non-managed occupants -------------------------
    for row in _retained(result):
        key, node = row['pod'], row['node']
        origin = baseline_pods.get(key)
        if origin is None:
            continue
        uid = origin['uid']
        seen = [(m, sid, pods[key]) for m, sid, pods in sample_pods if key in pods]
        if not seen:
            missing.append(_entry('retained_unobserved', f'{key} 预演保留在 {node}，但实际采样中不存在',
                                  evidence))
            continue
        first_minute, first_sid, first_pod = seen[0]
        if first_pod['uid'] != uid:
            deviations.append(_entry('same_name_replaced',
                                     f'{key} 应保留原实例，实际被同名实例 {first_pod["uid"]} 替换',
                                     {base_id, first_sid}, {'snapshot': first_sid, 'minute': first_minute,
                                                            'expected_uid': uid,
                                                            'actual_uid': first_pod['uid']}))
            continue
        bad = [(m, sid, pod) for m, sid, pod in seen if pod['node'] != node]
        if bad:
            minute, sid, pod = bad[0]
            deviations.append(_entry('retained_moved',
                                     f'{key} 应留在 {node}，实际出现在 {pod["node"]}',
                                     {sid}, {'snapshot': sid, 'minute': minute, 'node': pod['node']}))
        else:
            confirmed.append(_entry('retained_confirmed', f'{key} 保留在原节点 {node}',
                                    {sid for _, sid, _ in seen} | {base_id}))

    # ---- budget continuity: per-sample figures and window coverage ----------
    budgets = base.data['budgets']
    budget_by_key = {scoped(budget): budget for budget in budgets}
    workloads = base.by('workloads')
    observations_rows = []
    for sample in samples:
        minute, sid = sample['minute'], sample['id']
        state = State.from_snapshot(sample['snapshot'], [])
        rows = check(budgets, workloads, state, ())
        for row in rows:
            observations_rows.append({'minute': minute, 'snapshot': sid, **row})
            if not row['allowed']:
                deviations.append(_entry('budget_breach_observed',
                                         f'预算 {row["budget"]} 在第 {minute} 分钟被踩穿（就绪 {row["ready"]} < 保底 {row["minimum"]}）',
                                         {sid}, {'snapshot': sid, 'minute': minute,
                                                 'ready': row['ready'], 'minimum': row['minimum']}))
    windows = _risk_windows(result)
    end_minute = max([result['end_minute']] + [w['to_minute'] for w in windows]
                     + [s['minute'] for s in samples] + [0])
    gap_rows = _gaps(samples, end_minute, windows)
    for window in windows:
        covering = [s for s in samples if window['from_minute'] <= s['minute'] <= window['to_minute']]
        breach = [row for row in observations_rows
                  if window['from_minute'] <= row['minute'] <= window['to_minute'] and not row['allowed']]
        if breach:
            continue
        budget_names = sorted(
            row['budget'] for row in result['waves'][window['wave'] - 1]['budgets']
            if matches(budget_by_key[row['budget']], baseline_pods[window['pod']]))
        if covering:
            confirmed.append(_entry('budget_sampled_ok',
                                    f'{window["pod"]} 的风险窗口（第 {window["from_minute"]}–{window["to_minute"]} 分钟）'
                                    '内有采样且各采样点预算满足保底',
                                    {s['id'] for s in covering},
                                    {'budgets': budget_names, 'wave': window['wave']}))
        else:
            missing.append(_entry('budget_unprovable',
                                  f'{window["pod"]} 的风险窗口（第 {window["from_minute"]}–{window["to_minute"]} 分钟）'
                                  '没有任何采样，无法证明预算从未被踩穿',
                                  evidence, {'budgets': budget_names, 'wave': window['wave'],
                                             'reason': '替身最终就绪不能证明维护中间满足预算'}))

    # ---- observation gaps ---------------------------------------------------
    for gap in gap_rows:
        missing.append(_entry('observation_gap',
                              f'第 {gap["from_minute"]}–{gap["to_minute"]} 分钟无采样（{gap["phase"]}）',
                              evidence, gap))

    status = ('deviation_found' if deviations else
              'confirmed' if not (possible or missing) else 'partial')
    payload = {
        'ruleset': RULESET,
        'rehearsal': record['id'],
        'baseline_snapshot': base_id,
        'samples': sample_rows,
        'timeline': build_timeline(base, samples, result),
        'gaps': gap_rows,
        'budgets_observed': observations_rows,
        'confirmed': confirmed,
        'deviations': deviations,
        'possible': possible,
        'missing_evidence': missing,
        'status': status,
        'counts': {'confirmed': len(confirmed), 'deviations': len(deviations),
                   'possible': len(possible), 'missing_evidence': len(missing)},
    }
    return payload


def build_timeline(base, samples, result):
    """Walkable timeline: every sample with per-pod location versus the plan."""
    baseline_pods = _pods(base)
    planned = {}
    for wave in result['waves']:
        for move in wave.get('moves', []):
            planned[move['pod']] = {'from_node': move['from_node'], 'to_node': move['to_node'],
                                    'ready_at': move['ready_at'], 'wave': wave['index']}
    timeline = []
    for sample in samples:
        pods = _pods(sample['snapshot'])
        rows = []
        for key in sorted(set(baseline_pods) | set(pods)):
            before, after = baseline_pods.get(key), pods.get(key)
            if before is None:
                relation = 'added'
            elif after is None:
                relation = 'removed'
            elif before['uid'] != after['uid']:
                relation = 'same_name_replaced'
            elif before['node'] != after['node']:
                relation = 'moved'
            else:
                relation = 'unchanged'
            plan = planned.get(key)
            matches_plan = bool(plan and after and after['uid'] == before['uid']
                                and after['node'] == plan['to_node'])
            rows.append({'pod': key, 'relation': relation, 'matches_plan': matches_plan,
                         'node': after['node'] if after else None,
                         'uid': after['uid'] if after else None,
                         'baseline_uid': before['uid'] if before else None,
                         'ready': after['ready'] if after else None})
        timeline.append({'minute': sample['minute'], 'snapshot': sample['id'],
                         'timestamp': sample.get('timestamp'), 'note': sample.get('note', ''),
                         'pods': rows})
    return timeline


def open_case(archive, raw):
    data = observations.read(raw)
    rehearsal = archive.get(text_id(raw, 'rehearsal'))
    base = archive.input(rehearsal['inputs']['snapshot'])
    samples = load_samples(archive, data)
    return build(archive, rehearsal, base, data, samples, predecessor=None)


def text_id(raw, field):
    value = raw.get(field) if isinstance(raw, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise InputError(f'必须提供 {field}')
    return value


def load_samples(archive, data):
    return [{'minute': item['minute'], 'id': item['snapshot'],
             'snapshot': archive.input(item['snapshot']),
             'timestamp': item['timestamp'], 'note': item['note']}
            for item in data['observations']]


def append_case(archive, raw):
    predecessor_id = text_id(raw, 'predecessor')
    previous = archive.get_reconciliation(predecessor_id)
    if previous['rehearsal'] != text_id(raw, 'rehearsal'):
        raise InputError('补交采样必须关联同一预演档案')
    data = observations.read(raw, inherited_anchor=previous.get('anchor'))
    rehearsal = archive.get(previous['rehearsal'])
    base = archive.input(previous['baseline_snapshot'])
    merged = merge_intake(previous, data, archive)
    return build(archive, rehearsal, base, merged['intake'], merged['samples'], predecessor_id)


def merge_intake(previous, data, archive):
    prior_minutes = {s['minute'] for s in previous['samples']}
    for item in data['observations']:
        if item['minute'] in prior_minutes:
            raise InputError(f'第 {item["minute"]} 分钟已有采样，新版本不能覆盖交接所见')
    prior_intake = [{'snapshot': s['snapshot'], 'minute': s['minute'],
                     'timestamp': s.get('timestamp'), 'note': s.get('note', '')}
                    for s in previous['samples']]
    intake = dict(anchor=data['anchor'] or previous.get('anchor'),
                  observations=sorted(prior_intake + data['observations'], key=lambda e: e['minute']))
    samples = [{'minute': item['minute'], 'id': item['snapshot'],
                'snapshot': archive.input(item['snapshot']),
                'timestamp': item.get('timestamp'), 'note': item.get('note', '')}
               for item in intake['observations']]
    return {'intake': intake, 'samples': samples}


def build(archive, rehearsal, base, intake, samples, predecessor):
    payload = evaluate(rehearsal, base, samples)
    if predecessor:
        case = archive.get_reconciliation(predecessor)['case']
        version = archive.get_reconciliation(predecessor)['version'] + 1
    else:
        tag = archive.case_tag(rehearsal['id'])
        case = fingerprint({'rehearsal': rehearsal['id'], 'case': tag})[:12]
        version = 1
    payload = {'case': case, 'anchor': intake.get('anchor'), 'predecessor': predecessor,
               'version': version, **payload}
    identity = fingerprint(payload)
    archive.store_reconciliation(identity, payload)
    return {'id': identity, **payload}
