"""Case definitions and result summarising for the handover evidence set.

The handover manual quotes field values from these cases.  This module keeps the
plans, the constructed observation fixture and the expected field values in one
place so that ``rebuild.py`` and ``verify.py`` cannot drift apart.
"""

import json
from copy import deepcopy
from pathlib import Path

RULESET = 'perchcape-1'
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples' / 'estuary.json'
EVIDENCE = Path(__file__).resolve().parent / 'evidence'

ARCHIVE_A = [{'nodes': ['gull-ink'], 'wait': 0},
             {'nodes': ['tern-flint'], 'wait': 4}]
ARCHIVE_B = [{'nodes': ['gull-ink'], 'wait': 0},
             {'nodes': ['tern-flint'], 'wait': 0}]
SAND = [{'nodes': ['gull-sand'], 'wait': 0}]


def source_snapshot():
    return json.loads(SOURCE.read_bytes())


def observation_fixture():
    """A constructed example of what the next observation must look like.

    Not a cluster reading.  It models the state the crew should see at the end
    of ARCHIVE_B's warmup tail: both moved replicas present on heron-shale with
    new instance UIDs and ready, both maintenance targets cordoned
    (``schedulable: false`` is how a drained node appears in a snapshot).
    """
    raw = deepcopy(source_snapshot())
    raw['label'] = '河口池 · r4 · 演练观测夹具'
    for node in raw['nodes']:
        if node['name'] in ('gull-ink', 'tern-flint'):
            node['schedulable'] = False
    for pod in raw['pods']:
        if pod['name'] == 'beacon-0':
            pod.update(node='heron-shale', uid='pod-beacon-0-2', ready=True)
        if pod['name'] == 'sounder-0':
            pod.update(node='heron-shale', uid='pod-sounder-0-2', ready=True)
    return raw


# ``expect`` values are authored from the field semantics in the manual; rebuild
# refuses to write a bundle that does not match them.
CASES = [
    {
        'name': 'archive-A', 'kind': 'archive', 'snapshot': 'source',
        'waves': ARCHIVE_A, 'pressure': {},
        'claim': '两波都完成，末刻 pending 为空：全部替身已回暖。',
        'expect': {
            'status': 'completed', 'end_minute': 4,
            'pending': [],
            'last_budgets': [['estuary/beacon-min', 3, 3, 2, True],
                             ['estuary/core-floor', 6, 6, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'last_moves': [],
        },
    },
    {
        'name': 'archive-B', 'kind': 'archive', 'snapshot': 'source',
        'waves': ARCHIVE_B, 'pressure': {},
        'claim': '两波都完成，但末刻有两条回暖尾巴：completed 不等于全部恢复。',
        'expect': {
            'status': 'completed', 'end_minute': 0,
            'pending': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'last_budgets': [['estuary/beacon-min', 2, 2, 2, True],
                             ['estuary/core-floor', 4, 4, 4, True],
                             ['estuary/sounder-floor', 1, 1, 1, True]],
            'last_recovered': [], 'last_moves': [],
        },
    },
    {
        'name': 'A-next-gull-sand-now', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_A + SAND, 'pressure': {},
        'claim': 'A 全恢复后，立刻加 gull-sand（wait 0）可签字。',
        'expect': {
            'status': 'completed', 'end_minute': 4,
            'pending': [['estuary/beacon-1', 8]],
            'last_budgets': [['estuary/beacon-min', 3, 2, 2, True],
                             ['estuary/core-floor', 6, 5, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [],
            'last_moves': [['estuary/beacon-1', 'gull-sand', 'heron-shale', 8]],
        },
    },
    {
        'name': 'B-next-gull-sand-wait0', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + SAND, 'pressure': {},
        'claim': '手册里那条“有意选错”的波次：B 尾巴未结束就加 gull-sand，两条相交预算同时阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 0,
            'pending': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min', 'estuary/core-floor'],
            'last_budgets': [['estuary/beacon-min', 2, 1, 2, False],
                             ['estuary/core-floor', 4, 3, 4, False],
                             ['estuary/sounder-floor', 1, 1, 1, True]],
            'last_recovered': [], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-gull-sand-wait1', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + [{'nodes': ['gull-sand'], 'wait': 1}], 'pressure': {},
        'claim': '等 1 分钟仍不够：同两条预算仍阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 1,
            'pending': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min', 'estuary/core-floor'],
            'last_budgets': [['estuary/beacon-min', 2, 1, 2, False],
                             ['estuary/core-floor', 4, 3, 4, False],
                             ['estuary/sounder-floor', 1, 1, 1, True]],
            'last_recovered': [], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-gull-sand-wait2', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + [{'nodes': ['gull-sand'], 'wait': 2}], 'pressure': {},
        'claim': '等 2 分钟：sounder-0 回暖，core-floor 转为通过，beacon-min 仍阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 2,
            'pending': [['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min'],
            'last_budgets': [['estuary/beacon-min', 2, 1, 2, False],
                             ['estuary/core-floor', 5, 4, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [['estuary/sounder-0', 2]], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-gull-sand-wait3', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + [{'nodes': ['gull-sand'], 'wait': 3}], 'pressure': {},
        'claim': '等 3 分钟：beacon-0 尚未在刻内回暖，beacon-min 仍阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 3,
            'pending': [['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min'],
            'last_budgets': [['estuary/beacon-min', 2, 1, 2, False],
                             ['estuary/core-floor', 5, 4, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [['estuary/sounder-0', 2]], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-gull-sand-wait4', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + [{'nodes': ['gull-sand'], 'wait': 4}], 'pressure': {},
        'claim': '边界之后：等到第 4 分钟，两条预算同时通过，波次完成。',
        'expect': {
            'status': 'completed', 'end_minute': 4,
            'pending': [['estuary/beacon-1', 8]],
            'last_budgets': [['estuary/beacon-min', 3, 2, 2, True],
                             ['estuary/core-floor', 6, 5, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'last_moves': [['estuary/beacon-1', 'gull-sand', 'heron-shale', 8]],
        },
    },
    {
        'name': 'fresh-gull-sand-now', 'kind': 'probe', 'snapshot': 'source',
        'waves': SAND, 'pressure': {},
        'claim': '对照：同一份快照、同一目标、同一 wait，没有 B 的历史尾部时完成——阻断来自尾巴，不来自波次本身。',
        'expect': {
            'status': 'completed', 'end_minute': 0,
            'pending': [['estuary/beacon-1', 4]],
            'last_budgets': [['estuary/beacon-min', 3, 2, 2, True],
                             ['estuary/core-floor', 6, 5, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [],
            'last_moves': [['estuary/beacon-1', 'gull-sand', 'heron-shale', 4]],
        },
    },
    {
        'name': 'A-next-heron-shale-now', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_A + [{'nodes': ['heron-shale'], 'wait': 0}], 'pressure': {},
        'claim': '反面：全部恢复也不等于任意目标可开；把接收替身的 heron-shale 撤空，两条预算同时阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 4,
            'pending': [],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min', 'estuary/core-floor'],
            'last_budgets': [['estuary/beacon-min', 3, 1, 2, False],
                             ['estuary/core-floor', 6, 3, 4, False],
                             ['estuary/sounder-floor', 2, 1, 1, True]],
            'last_recovered': [], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-tern-reed-now', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + [{'nodes': ['tern-reed'], 'wait': 0}], 'pressure': {},
        'claim': 'B 在尾巴未结束时，换目标也开不了：core-floor 与 sounder-floor 阻断。',
        'expect': {
            'status': 'blocked', 'end_minute': 0,
            'pending': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/core-floor', 'estuary/sounder-floor'],
            'last_budgets': [['estuary/beacon-min', 2, 2, 2, True],
                             ['estuary/core-floor', 4, 2, 4, False],
                             ['estuary/sounder-floor', 1, 0, 1, False]],
            'last_recovered': [], 'last_moves': [],
        },
    },
    {
        'name': 'B-next-gull-sand-now-then-tern-reed', 'kind': 'probe', 'snapshot': 'source',
        'waves': ARCHIVE_B + SAND + [{'nodes': ['tern-reed'], 'wait': 9}], 'pressure': {},
        'claim': '未试算：前一波阻断后，后续波写入档案但从未评估（status skipped，minute 为空，无预算字段）。',
        'expect': {
            'status': 'blocked', 'end_minute': 0,
            'pending': [['estuary/sounder-0', 2], ['estuary/beacon-0', 4]],
            'blocker_code': 'budget',
            'blocker_budgets': ['estuary/beacon-min', 'estuary/core-floor'],
            'last_budgets': [['estuary/beacon-min', 2, 1, 2, False],
                             ['estuary/core-floor', 4, 3, 4, False],
                             ['estuary/sounder-floor', 1, 1, 1, True]],
            'last_recovered': [], 'last_moves': [],
            'skipped': [4],
        },
    },
    {
        'name': 'observation-after-B-gull-sand-now', 'kind': 'fixture', 'snapshot': 'observed',
        'waves': SAND, 'pressure': {},
        'claim': '观测契约（构造夹具，非集群读数）：新观测显示两条尾巴已就绪、两个目标已 cordon，此时 wait 0 可签。',
        'expect': {
            'status': 'completed', 'end_minute': 0,
            'pending': [['estuary/beacon-1', 4]],
            'last_budgets': [['estuary/beacon-min', 3, 2, 2, True],
                             ['estuary/core-floor', 6, 5, 4, True],
                             ['estuary/sounder-floor', 2, 2, 1, True]],
            'last_recovered': [],
            'last_moves': [['estuary/beacon-1', 'gull-sand', 'heron-shale', 4]],
        },
    },
]


def last_evaluated(result):
    for wave in reversed(result['waves']):
        if wave['status'] != 'skipped':
            return wave
    raise AssertionError('结果里没有已评估的波次')


def summarize(result):
    def ordered(items):
        return [[item['pod'], item['minute']] for item in items]

    def budgets(wave):
        return [[row['budget'], row['ready'], row['after'], row['minimum'], row['allowed']]
                for row in wave.get('budgets', [])]

    def moves(wave):
        return [[row['pod'], row['from_node'], row['to_node'], row['ready_at']]
                for row in wave.get('moves', [])]

    last = last_evaluated(result)
    return {
        'status': result['status'],
        'end_minute': result['end_minute'],
        'drained': result['drained'],
        'pending': ordered(result['pending']),
        'blocker_code': (last.get('blocker') or {}).get('code'),
        'blocker_budgets': (last.get('blocker') or {}).get('budgets', []),
        'last_budgets': budgets(last),
        'last_recovered': ordered(last.get('recovered', [])),
        'last_moves': moves(last),
        'last_retained': last.get('retained', []),
        'skipped': [wave['index'] for wave in result['waves'] if wave['status'] == 'skipped'],
        'waves': [{'index': wave['index'], 'nodes': wave['nodes'], 'wait': wave['wait'],
                   'minute': wave['minute'], 'status': wave['status'],
                   'keys': sorted(wave)} for wave in result['waves']],
    }


def check(expect, actual, label):
    """Compare the authored expectations with a computed summary."""
    problems = []
    for key, wanted in expect.items():
        got = actual.get(key)
        if got != wanted:
            problems.append(f'{key}: 期望 {wanted!r}，实际 {got!r}')
    if problems:
        raise AssertionError(f'{label} 与手册不符：\n  ' + '\n  '.join(problems))
