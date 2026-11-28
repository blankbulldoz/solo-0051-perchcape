"""Offline execution sheets and shift backfills for a completed rehearsal.

A runbook freezes one passed rehearsal into per-node check steps. Backfills
are append-only reports from the field. Their merged status is always
computed from observation timestamps, never from import order, so importing
the same report twice is harmless and a late report cannot overwrite a newer
correction. The original rehearsal archive keeps its own prediction.
"""
from datetime import datetime, timezone

from .canonical import encode, fingerprint
from .errors import InputError
from .fields import array, flag, obj, text

RUNBOOK_FORMAT = 'perchcape-runbook-1'
SHEET_FORMAT = 'perchcape-runbook-sheet-1'
BACKFILL_FORMAT = 'perchcape-backfill-1'

STATUSES = ('pending', 'done', 'failed')
LABELS = {'node_drained': '撤离目标节点', 'replacement_created': '创建替身',
          'replacement_ready': '替身就绪', 'daemon_retained': '原机保留'}
BLOCKING = ('conflict', 'failed', 'prerequisite')
ATTENTION = ('node_drift', 'time_drift')
INSTRUCTIONS = [
    '离线填写：把已核对的行动 status 改为 done 或 failed，并填写 observed_at。',
    'observed_at 使用带时区的 ISO-8601 时间，例如 2026-11-28T01:20:00+08:00；它是合并记录的唯一时钟。',
    'actual_node 记录实际落点；actual_at 记录实际时间，可填预演分钟数或 ISO-8601 时间。',
    '新观察按 observed_at 覆盖更早记录；同一时刻内容不同会标记冲突，不会放行波次。',
    '实际落点或时间与预演不同会进入“需重新核对”；复核后在较新的观察上把 review 设为 true。',
    '未变更的行动保持 pending，pending 不会写入档案；整份回填可以安全地重复导入。',
]


def _optional(value, field, maximum=500):
    if value is None or value == '':
        return None
    result = text(value, field)
    if len(result) > maximum:
        raise InputError(f'{field} 不能超过 {maximum} 个字符')
    return result


def _detail(value, field, maximum=200):
    if value is None or value == '':
        return None
    if type(value) is int:
        if not 0 <= value <= 1_000_000:
            raise InputError(f'{field} 必须是 0–1000000 的整数')
        return str(value)
    result = text(value, field)
    if len(result) > maximum:
        raise InputError(f'{field} 不能超过 {maximum} 个字符')
    return result


def _moment(value, field):
    raw = text(value, field)
    try:
        moment = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError as exc:
        raise InputError(f'{field} 必须是带时区的 ISO-8601 时间') from exc
    if moment.tzinfo is None:
        raise InputError(f'{field} 必须包含时区')
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _minute(value):
    if value is not None and value.isascii() and value.isdigit() and len(value) <= 5:
        return int(value)
    return None


def _step(wave, action, node=None, pod=None, from_node=None, to_node=None,
          ready_at=None, generation=None, minute=None, wait=None):
    return {'id': f'{wave}:{action}:{pod or node}', 'wave': wave, 'action': action,
            'label': LABELS[action], 'node': node, 'pod': pod, 'from_node': from_node,
            'to_node': to_node, 'ready_at': ready_at, 'generation': generation,
            'minute': minute, 'wait': wait}


def build(record, snapshot):
    """Derive the immutable execution sheet for a passed rehearsal."""
    result = record['result']
    if result.get('status') != 'completed':
        raise InputError('只有已通过的预演可以生成执行单')
    pods = snapshot.by('pods')
    steps = []
    for wave in result['waves']:
        index, minute, wait = wave['index'], wave['minute'], wave['wait']
        for node in wave['nodes']:
            steps.append(_step(index, 'node_drained', node=node, minute=minute, wait=wait))
        for move in wave['moves']:
            shared = dict(node=move['from_node'], pod=move['pod'], from_node=move['from_node'],
                          to_node=move['to_node'], ready_at=move['ready_at'],
                          generation=move['generation'], minute=minute, wait=wait)
            steps.append(_step(index, 'replacement_created', **shared))
            steps.append(_step(index, 'replacement_ready', **shared))
        for pod in wave['retained']:
            resident = pods.get(pod)
            steps.append(_step(index, 'daemon_retained', node=resident['node'] if resident else None,
                               pod=pod, minute=minute, wait=wait))
    return {'format': RUNBOOK_FORMAT, 'label': snapshot.data['label'],
            'rehearsal': record['id'], 'snapshot': record['inputs']['snapshot'],
            'ruleset': record['inputs']['ruleset'],
            'plan': {'waves': record['inputs']['waves'], 'pressure': record['inputs']['pressure']},
            'prediction': result, 'steps': steps}


def identity(record):
    """One execution sheet per rehearsal and ruleset; content-addressed."""
    return fingerprint({'format': record['format'], 'rehearsal': record['rehearsal'],
                        'ruleset': record['ruleset']})


def sheet(record):
    """Return the offline fill-in artifact for a frozen runbook."""
    observations = [{'step': step['id'], 'wave': step['wave'], 'action': step['action'],
                     'label': step['label'], 'node': step['node'], 'pod': step['pod'],
                     'from_node': step['from_node'], 'to_node': step['to_node'],
                     'ready_at': step['ready_at'], 'generation': step['generation'],
                     'minute': step['minute'], 'status': 'pending', 'observed_at': None,
                     'actual_node': None, 'actual_at': None, 'note': None, 'review': False}
                    for step in record['steps']]
    return {'format': SHEET_FORMAT, 'runbook': record['id'], 'rehearsal': record['rehearsal'],
            'snapshot': record['snapshot'], 'ruleset': record['ruleset'], 'label': record['label'],
            'prediction': record['prediction'], 'instructions': list(INSTRUCTIONS),
            'reporter': '', 'observations': observations}


def read_backfill(raw, record):
    """Normalize one filled sheet into an immutable backfill payload."""
    data = obj(raw, '回填')
    if 'format' in data and data['format'] != SHEET_FORMAT:
        raise InputError('回填格式不是执行单')
    if data.get('runbook') != record['id']:
        raise InputError('回填不属于这份执行单')
    reporter = _optional(data.get('reporter'), '回填人', 200) or '未署名'
    known = {step['id']: step for step in record['steps']}
    observations, seen = [], set()
    for value in array(data.get('observations'), '回填观察'):
        item = obj(value, '回填观察')
        step_id = text(item.get('step'), '行动标识')
        if step_id not in known:
            raise InputError(f'执行单没有行动 {step_id}')
        if step_id in seen:
            raise InputError(f'回填重复包含行动 {step_id}')
        seen.add(step_id)
        status = item.get('status')
        if status not in STATUSES:
            raise InputError('行动状态必须是 pending、done 或 failed')
        if status == 'pending':
            continue
        step = known[step_id]
        if 'action' in item and item['action'] != step['action']:
            raise InputError(f'{step_id} 的行动类型与执行单不同')
        if 'wave' in item and item['wave'] != step['wave']:
            raise InputError(f'{step_id} 的波次与执行单不同')
        observed = {'step': step_id, 'status': status,
                    'observed_at': _moment(item.get('observed_at'), '观察时间'),
                    'actual_node': _detail(item.get('actual_node'), '实际节点'),
                    'actual_at': _detail(item.get('actual_at'), '实际时间'),
                    'note': _optional(item.get('note'), '观察备注'),
                    'review': flag(item.get('review', False), '复核标记')}
        if status == 'done' and observed['actual_node'] is None:
            raise InputError(f'{step_id} 已证实完成，必须填写实际落点')
        observations.append(observed)
    if not observations:
        raise InputError('回填至少需要一条 done 或 failed 观察')
    observations.sort(key=lambda item: item['step'])
    return {'format': BACKFILL_FORMAT, 'runbook': record['id'], 'rehearsal': record['rehearsal'],
            'snapshot': record['snapshot'], 'ruleset': record['ruleset'], 'reporter': reporter,
            'observations': observations}


def _state(observation):
    return encode([observation['status'], observation['actual_node'], observation['actual_at'],
                   observation.get('review', False)])


def _business(observation):
    """The observed content, ignoring whether a reviewer has accepted it."""
    return encode([observation['status'], observation['actual_node'], observation['actual_at']])


def _effective(history):
    """Order by observation time; the newest time wins, ties must agree."""
    ordered = sorted(history, key=lambda item: (item['observed_at'], item['backfill'], _state(item)))
    newest = ordered[-1]['observed_at']
    top = [item for item in ordered if item['observed_at'] == newest]
    return ordered, newest, top, len({_business(item) for item in top}) > 1


def _expected_node(step):
    return step['to_node'] if step['to_node'] is not None else step['node']


def _view_step(step, history):
    if not history:
        return dict(step) | {'status': 'pending', 'observed_at': None, 'actual_node': None,
                             'actual_at': None, 'note': None, 'reviewed': False, 'history': [],
                             'superseded': 0, 'corrected': False, 'findings': [],
                             'blocking': False, 'sufficient': False}
    history, newest, top, conflict = _effective(history)
    chosen = top[-1]
    status = 'conflict' if conflict else chosen['status']
    actual_node = None if conflict else chosen['actual_node']
    actual_at = None if conflict else chosen['actual_at']
    findings = []
    if conflict:
        findings.append('conflict')
    elif status == 'failed':
        findings.append('failed')
    elif step['action'] in ('replacement_created', 'replacement_ready', 'daemon_retained') \
            and actual_node is not None and _expected_node(step) is not None \
            and actual_node != _expected_node(step):
        findings.append('node_drift')
    if actual_at is not None and step['action'] == 'replacement_ready' \
            and step['ready_at'] is not None:
        minute = _minute(actual_at)
        if minute is not None and minute != step['ready_at']:
            findings.append('time_drift')
    reviewed = not conflict and status == 'done' and any(item['review'] for item in top)
    blocking = status != 'done' or any(code in BLOCKING for code in findings
                                       if code not in ATTENTION) \
        or (not reviewed and any(code in ATTENTION for code in findings))
    superseded = len({_business(item) for item in history
                      if item['observed_at'] < newest and _business(item) != _business(chosen)})
    return dict(step) | {'status': status, 'observed_at': newest, 'actual_node': actual_node,
                         'actual_at': actual_at, 'note': None if conflict else chosen['note'],
                         'observed_by': chosen['reporter'],
                         'reviewed': reviewed, 'history': history, 'superseded': superseded,
                         'corrected': bool(superseded), 'findings': findings,
                         'blocking': blocking,
                         'sufficient': status == 'done' and not blocking}


def _prerequisite_gaps(steps):
    """A ready report only counts once the same replacement is reported created."""
    created = {(step['wave'], step['pod']): step for step in steps
               if step['action'] == 'replacement_created'}
    for step in steps:
        if step['action'] != 'replacement_ready' or step['status'] != 'done':
            continue
        maker = created.get((step['wave'], step['pod']))
        if maker is not None and maker['status'] != 'done' \
                and 'prerequisite' not in step['findings']:
            step['findings'].append('prerequisite')
            step['blocking'] = True
            step['sufficient'] = False


def _wave_rows(steps):
    waves = []
    for number in sorted({step['wave'] for step in steps}):
        rows = [step for step in steps if step['wave'] == number]
        complete = all(row['sufficient'] for row in rows)
        waves.append({'wave': number,
                      'nodes': sorted({row['node'] for row in rows
                                       if row['action'] == 'node_drained'}),
                      'done': sum(row['status'] == 'done' for row in rows), 'total': len(rows),
                      'verified': sum(row['sufficient'] for row in rows),
                      'complete': complete,
                      'blocking': [row['id'] for row in rows if row['blocking']],
                      'attention': [row['id'] for row in rows if row['findings']]})
    startable = True
    for wave in waves:
        wave['startable'] = startable
        startable = startable and wave['complete']
    return waves


def _lineage(backfills):
    rows = []
    for item in backfills:
        stamps = sorted(observation['observed_at'] for observation in item['observations'])
        rows.append({'id': item['id'], 'reporter': item['reporter'],
                     'observations': len(item['observations']),
                     'first_observed': stamps[0], 'last_observed': stamps[-1]})
    return sorted(rows, key=lambda row: (row['first_observed'], row['id']))


def view(record, backfills):
    """Merge append-only backfills into the current picture of a runbook."""
    history = {}
    for backfill in sorted(backfills, key=lambda item: item['id']):
        for observation in backfill['observations']:
            history.setdefault(observation['step'], []).append(
                dict(observation) | {'backfill': backfill['id'], 'reporter': backfill['reporter']})
    steps = [_view_step(step, history.get(step['id'], [])) for step in record['steps']]
    _prerequisite_gaps(steps)
    waves = _wave_rows(steps)

    current = next((wave['wave'] for wave in waves if not wave['complete']), None)
    next_steps = [row for row in steps if row['wave'] == current and not row['sufficient']]
    recheck = [row for row in steps
               if not row['reviewed'] and (row['findings'] or row['corrected'])]
    started = any(row['status'] != 'pending' for row in steps)
    status = 'pending' if not started else 'complete' if current is None else 'in_progress'
    return {'id': record['id'], 'format': record['format'], 'label': record['label'],
            'rehearsal': record['rehearsal'], 'snapshot': record['snapshot'],
            'ruleset': record['ruleset'], 'plan': record['plan'],
            'prediction': record['prediction'], 'status': status, 'waves': waves,
            'next_wave': current, 'next': next_steps, 'recheck': recheck, 'steps': steps,
            'lineage': {'runbook': record['id'], 'rehearsal': record['rehearsal'],
                        'snapshot': record['snapshot'], 'ruleset': record['ruleset'],
                        'backfills': _lineage(backfills)},
            'backfills': sorted(backfills, key=lambda item: item['id'])}
