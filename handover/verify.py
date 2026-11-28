"""Independently verify the committed handover evidence.

Reads only the frozen JSON bundles and the source snapshot; recomputes every
claim with the public model functions and checks the integrity identifiers.
Deliberately does not import ``evidence_lib``'s expectations, so a wrong
expectation cannot hide behind a matching rebuild.

    python3 -I handover/verify.py
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from perchcape.archive import Archive
from perchcape.canonical import fingerprint, encode
from perchcape.errors import IntegrityError
from perchcape.store import Store

EVIDENCE = HERE / 'evidence'
SOURCE = HERE.parent / 'examples' / 'estuary.json'
FAILURES = []


def require(condition, message):
    if not condition:
        FAILURES.append(message)


def load(name):
    return json.loads((EVIDENCE / f'{name}.json').read_bytes())


def archive_over(directory, raw):
    archive = Archive(Store(directory))
    return archive, archive.freeze(raw)['id']


def replay(name, raw):
    """Re-record a committed bundle's inputs against a scratch archive."""
    bundle = load(name)
    evidence = bundle['evidence']
    with __import__('tempfile').TemporaryDirectory() as directory:
        archive, key = archive_over(directory, raw)
        require(key == evidence['inputs']['snapshot'],
                f'{name}: 快照摘要 {key[:12]} 与档案 {evidence["inputs"]["snapshot"][:12]} 不符')
        record = archive.record(key, {'waves': evidence['inputs']['waves'],
                                      'pressure': evidence['inputs']['pressure']}, {})
        return evidence, record


def main():
    source = json.loads(SOURCE.read_bytes())
    manifest = json.loads((EVIDENCE / 'manifest.json').read_bytes())

    require(fingerprint(source) == manifest['source']['raw_sha256'],
            '源快照文件已与证据清单不符')
    require(set(manifest) - {'source'} == {path.stem for path in EVIDENCE.glob('*.json')
                                           if path.stem != 'manifest'},
            '清单与证据文件集合不一致')

    # Re-freeze the exact snapshot used by every non-fixture case.
    with __import__('tempfile').TemporaryDirectory() as directory:
        archive = Archive(Store(directory))
        key = archive.freeze(source)['id']
        require(key == manifest['source']['snapshot_id'], '源快照冻结摘要与清单不符')

    for name, row in sorted(manifest.items()):
        if name == 'source':
            continue
        bundle = load(name)
        data = encode(bundle)
        require(fingerprint(bundle) == row['sha256'], f'{name}: 文件摘要与清单不符')
        require(len(data) == row['bytes'], f'{name}: 字节数与清单不符')
        evidence = bundle['evidence']
        payload = {'inputs': evidence['inputs'], 'result': evidence['result']}
        require(fingerprint(payload) == evidence['id'], f'{name}: 档案标识不是内容摘要')
        require(evidence['id'] == row['evidence'], f'{name}: 档案标识与清单不符')
        require(evidence['inputs']['ruleset'] == 'perchcape-1', f'{name}: 规约版本不同')
        # The archived snapshot must match the committed snapshot payload.
        require(bundle['snapshot']['schema'] == 1, f'{name}: 快照版本异常')
        require(evidence['inputs']['snapshot'] == fingerprint(bundle['snapshot'])
                or evidence['inputs']['snapshot'] == row['snapshot'],
                f'{name}: 归档快照与输入引用不符')

    # Independent recomputation of every committed result from its own archive.
    with __import__('tempfile').TemporaryDirectory() as directory:
        archive = Archive(Store(directory))
        for name, row in sorted(manifest.items()):
            if name == 'source':
                continue
            bundle = load(name)
            snapshot_payload = bundle['snapshot']
            evidence = bundle['evidence']
            key = archive.freeze(snapshot_payload)['id']
            require(key == evidence['inputs']['snapshot'],
                    f'{name}: 归档快照复冻结摘要与引用不符')
            record = archive.record(key, {'waves': evidence['inputs']['waves'],
                                          'pressure': evidence['inputs']['pressure']},
                                    evidence['inputs']['pressure'])
            require(record['id'] == evidence['id'],
                    f'{name}: 相同输入未得到相同档案')
            require(record['result'] == evidence['result'],
                    f'{name}: 复算结果与归档结果不同')

    claims(manifest)
    if FAILURES:
        print('证据校验失败：', *FAILURES, sep='\n  ')
        return 1
    print(f'证据自洽：{len(manifest) - 1} 份档案全部可复算，字段声明逐条成立。')
    return 0


def wave(result, index):
    return result['waves'][index - 1]


def claims(manifest):
    """The specific statements HANDOVER.md makes, checked against bundles."""
    a = load('archive-A')
    b = load('archive-B')
    ra, rb = a['evidence']['result'], b['evidence']['result']

    require(ra['status'] == rb['status'] == 'completed',
            '两份交接档案整体状态都应为 completed')
    require(ra['pending'] == [], 'A 末刻应有零条 pending')
    require(rb['pending'] == [dict(pod='estuary/sounder-0', node='heron-shale', minute=2),
                              dict(pod='estuary/beacon-0', node='heron-shale', minute=4)],
            'B 末刻应保留两条 pending 回暖尾巴')
    require(ra['drained'] == rb['drained'] == ['gull-ink', 'tern-flint'],
            '两份档案撤离节点集合应相同')
    require(a['evidence']['inputs']['snapshot'] == b['evidence']['inputs']['snapshot'],
            '两份档案必须绑定同一份快照')
    require(a['evidence']['inputs']['waves'][0] == b['evidence']['inputs']['waves'][0],
            '两份档案第一波输入应相同')
    require(a['evidence']['inputs']['waves'][1]['wait'] == 4
            and b['evidence']['inputs']['waves'][1]['wait'] == 0,
            '两份档案只有第二波 wait 不同（4 与 0）')
    require(fingerprint(ra['waves'][0]) == fingerprint(rb['waves'][0]),
            '第一波结果应逐字段相同')
    require(ra['waves'][0]['pending'] != [], 'A 第一波后也应有尾巴（第二波前须回暖）')
    require(ra['waves'][1]['recovered'] == [dict(pod='estuary/sounder-0', node='heron-shale', minute=2),
                                            dict(pod='estuary/beacon-0', node='heron-shale', minute=4)],
            'A 第二波应记录两条 recovered 事件')
    require(ra['waves'][1]['pending'] == [], 'A 第二波后 pending 应为空')
    require(rb['waves'][1]['recovered'] == [] and rb['waves'][1]['pending'] != [],
            'B 第二波既未回暖，pending 仍在')
    require(rb['end_minute'] == 0 and ra['end_minute'] == 4,
            'B 的观测刻是第 0 分钟，A 是第 4 分钟')

    probes = {
        'B-next-gull-sand-wait0': ('budget', ['estuary/beacon-min', 'estuary/core-floor'], 0),
        'B-next-gull-sand-wait1': ('budget', ['estuary/beacon-min', 'estuary/core-floor'], 1),
        'B-next-gull-sand-wait2': ('budget', ['estuary/beacon-min'], 2),
        'B-next-gull-sand-wait3': ('budget', ['estuary/beacon-min'], 3),
    }
    for name, (code, budgets, minute) in probes.items():
        result = load(name)['evidence']['result']
        last = result['waves'][-1]
        require(result['status'] == 'blocked', f'{name}: 应整体 blocked')
        require(last['status'] == 'blocked' and last['blocker']['code'] == code,
                f'{name}: 阻断码应为 {code}')
        require(last['blocker']['budgets'] == budgets,
                f'{name}: 阻断预算集合应为 {budgets}')
        require(last['minute'] == minute, f'{name}: 波次开始刻应为第 {minute} 分钟')

    boundary = load('B-next-gull-sand-wait4')['evidence']['result']
    require(boundary['status'] == 'completed',
            'wait 4 应从 blocked 翻转为 completed——即边界')
    require(boundary['waves'][-1]['recovered'] == [
        dict(pod='estuary/sounder-0', node='heron-shale', minute=2),
        dict(pod='estuary/beacon-0', node='heron-shale', minute=4)],
        'wait 4 应恰好收回两条尾巴')

    blocked0 = load('B-next-gull-sand-wait0')['evidence']['result']['waves'][-1]
    healed2 = load('B-next-gull-sand-wait2')['evidence']['result']['waves'][-1]
    for row in blocked0['budgets']:
        require(row['allowed'] is (row['budget'] == 'estuary/sounder-floor'),
                'wait 0 时应只有 sounder-floor 通过')
        require(row['after'] == row['ready'] - len(row['lost']),
                'after 必须等于 ready 减去 lost 条数')
        require(row['allowed'] or row['after'] < row['minimum'],
                '预算阻断必须对应 after 低于 minimum')
    core = next(row for row in healed2['budgets'] if row['budget'] == 'estuary/core-floor')
    beacon = next(row for row in healed2['budgets'] if row['budget'] == 'estuary/beacon-min')
    require(core['allowed'] and not beacon['allowed'],
            'wait 2 应只有 core-floor 恢复通过')
    require(beacon['ready'] == 2 and beacon['minimum'] == 2 and beacon['after'] == 1,
            'wait 2 时 beacon-min 仍因损失后低于保底而阻断')

    fresh = load('fresh-gull-sand-now')['evidence']['result']
    require(fresh['status'] == 'completed',
            '对照：同一目标单独预演应完成——阻断源自 B 的尾巴，不是目标本身')
    require(fresh['waves'][-1]['budgets'] != blocked0['budgets'],
            '对照波次的预算数值应与 B 叠加波次不同')

    heron = load('A-next-heron-shale-now')['evidence']['result']
    require(heron['status'] == 'blocked',
            'A 全恢复后撤空 heron-shale 仍应阻断——恢复不等于任意目标可开')
    require(heron['waves'][-1]['blocker']['budgets'] == ['estuary/beacon-min', 'estuary/core-floor'],
            'heron-shale 阻断应为同样两条预算')

    skipped = load('B-next-gull-sand-now-then-tern-reed')['evidence']['result']
    tail = skipped['waves'][-1]
    require(tail['index'] == 4 and tail['status'] == 'skipped' and tail['minute'] is None,
            '未试算波次应为 skipped 且 minute 为 null')
    require(set(tail) == {'index', 'nodes', 'wait', 'status', 'minute'},
            'skipped 波次不应带预算、落位或阻断字段')
    require(skipped['end_minute'] == 0,
            'skipped 波次不推进时钟')

    observed = load('observation-after-B-gull-sand-now')['evidence']
    require(observed['result']['status'] == 'completed' and observed['result']['end_minute'] == 0,
            '观测夹具上的 wait 0 应可签')
    pods = {f"{pod['namespace']}/{pod['name']}": pod for pod in load('observation-after-B-gull-sand-now')['snapshot']['pods']}
    require(pods['estuary/beacon-0']['node'] == 'heron-shale'
            and pods['estuary/beacon-0']['ready'] is True
            and pods['estuary/beacon-0']['uid'] != 'pod-beacon-0-1',
            '观测夹具要求 beacon-0 已在新节点就绪且为新实例')
    nodes = {node['name']: node for node in load('observation-after-B-gull-sand-now')['snapshot']['nodes']}
    require(nodes['gull-ink']['schedulable'] is False and nodes['tern-flint']['schedulable'] is False,
            '观测夹具要求两个维护目标已停调度')


if __name__ == '__main__':
    sys.exit(main())
