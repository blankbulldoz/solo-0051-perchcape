"""历史档案复算与下载的可重复验证。

检查全部通过短生命周期的生产 HTTP 服务运行，状态写入一次性临时目录，
不触碰调用者已有的 ``.perchcape-state``。故障材料（截断、缺件、同名替换、
遗留临时文件）都注入临时目录，并在每个场景后恢复，确保已发出的档案不被污染。

检查把四类读取路径显式区分开：

- ``intact``    读到旧原件：摘要自洽、配对闭合、复算一致；
- ``missing``   缺件：HTTP 404，MissingError；
- ``incomplete`` 文件不完整：HTTP 409 且提示"无法解析"；
- ``conflict``  错误替换：HTTP 409 且提示"摘要/规则版本不同"。
"""
import json
import threading
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import RULESET
from .api import API, PREFIX
from .archive import Archive
from .canonical import encode, fingerprint
from .evidence_audit import AuditFailure, audit_file
from .example import sample
from .http import server
from .store import Store

WAVES = [{'nodes': ['gull-ink'], 'wait': 0}, {'nodes': ['gull-sand'], 'wait': 4}]


class CheckFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailure(message)


class HttpClient:
    def __init__(self, base):
        self.base = base

    def call(self, route, payload=None, expect=200):
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {'Content-Type': 'application/json'} if body is not None else {}
        request = Request(self.base + PREFIX + route, data=body, headers=headers)
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            require(response.status == expect,
                    f'{route} 期望 HTTP {expect}，实际 HTTP {response.status}')
            return response.status, dict(response.headers), response.read()

    def json(self, route, payload=None, expect=200):
        _, _, raw = self.call(route, payload, expect)
        return json.loads(raw)

    def raw(self, route, expect=200):
        return self.call(route, None, expect)


def _recreated_snapshot(original, new_uid):
    """与原快照同名但实例 UID 不同的节点复建（对应 compare 的 replaced）。"""
    changed = deepcopy(original)
    changed['nodes'][0]['uid'] = new_uid
    return changed


def _scenario_baseline(client):
    """一次成功录入：冻结、出档案、重复提交幂等、列表可见、下载与复算。"""
    original = client.json('example')
    snapshot = client.json('snapshots', original)
    snapshot_id = snapshot['id']
    require(len(snapshot_id) == 64 and all(c in '0123456789abcdef' for c in snapshot_id),
            '快照标识不是 64 位十六进制摘要')

    # 仅排序不同的重复录入必须得到同一摘要。
    reordered = original | {'pods': list(reversed(original['pods']))}
    require(client.json('snapshots', reordered)['id'] == snapshot_id,
            '同输入仅排序变化时摘要改变，规范化不稳定')

    plan = {'snapshot': snapshot_id, 'waves': WAVES}
    record = client.json('rehearsals', plan)
    identity = record['id']
    repeat = client.json('rehearsals', plan)
    require(repeat['id'] == identity, '相同输入产出了不同档案，违反一份档案承诺')
    require(record['inputs']['snapshot'] == snapshot_id, '档案未绑定原快照标识')
    require(record['inputs']['ruleset'] == RULESET, '档案未记录当前规则版本')

    listing = client.json('rehearsals')
    require(identity in listing['ids'], '已发布档案未出现在档案摘要列表')

    status, headers, bundle_raw = client.raw(f'rehearsals/{identity}/bundle')
    require(headers.get('Content-Disposition') ==
            f'attachment; filename="perchcape-{identity[:12]}.json"',
            '下载缺少附件文件名，无法与档案标识对应')
    require(headers.get('Cache-Control') == 'no-store', '证据下载允许了缓存')
    require(headers.get('X-Content-Type-Options') == 'nosniff', '下载缺少 nosniff 头')

    replay = client.json(f'rehearsals/{identity}/replay')
    require(replay['matches'] is True and replay['id'] == identity,
            '在线复算与历史结果不一致')
    return dict(original=original, snapshot_id=snapshot_id, identity=identity,
                bundle_raw=bundle_raw, plan=plan)


def _scenario_new_snapshot(client, baseline):
    """新快照（含同名节点复建）不得污染已发出的档案。"""
    original, snapshot_id, identity = (baseline['original'], baseline['snapshot_id'],
                                       baseline['identity'])
    recreated = _recreated_snapshot(original, 'node-gull-ink-recreated')
    new_id = client.json('snapshots', recreated)['id']
    require(new_id != snapshot_id, '同名节点复建后摘要未变化，无法区分实例')

    compare = client.json('compare', {'left': snapshot_id, 'right': new_id})
    node_rows = {row['key']: row for row in compare['changes']['nodes']}
    row = node_rows['gull-ink']
    require(row['status'] == 'replaced' and row['fields']['uid']
            == ['node-gull-ink-1', 'node-gull-ink-recreated'],
            '同名节点复建未被识别为 replaced，错读会被掩盖')

    # 新快照可以产生自己的档案，但旧档案必须仍然指向旧原件。
    new_record = client.json('rehearsals',
                             {'snapshot': new_id, 'waves': WAVES})
    require(new_record['id'] != identity, '不同快照复用了旧档案标识')
    bundle = client.json(f'rehearsals/{identity}/bundle')
    require(bundle['evidence']['inputs']['snapshot'] == snapshot_id,
            '新快照落位后旧档案改指了新快照')
    require(bundle['snapshot']['nodes'][0]['uid'] == 'node-gull-ink-1',
            '旧档案下载件被同名复建节点替换')
    replay = client.json(f'rehearsals/{identity}/replay')
    require(replay['matches'] is True, '新快照录入后旧档案无法再复算')
    return dict(new_id=new_id, new_identity=new_record['id'])


def _classify(route, client, kind, fragment):
    """注入故障后按 HTTP 状态与错误措辞归类读取路径。"""
    status, _, raw = client.call(route, expect=404 if kind == 'missing' else 409)
    message = json.loads(raw)['error']
    if kind == 'missing':
        require(status == 404 and '找不到' in message,
                f'{route} 缺件未归类为 404 缺件：{message}')
    elif kind == 'incomplete':
        require('无法解析' in message, f'{route} 不完整文件未归类为解析失败：{message}')
    else:
        require(fragment in message, f'{route} 错误替换未归类为摘要冲突：{message}')
    return dict(route=route, kind=kind, status=status, error=message)


def _scenario_fault_matrix(client, store, baseline, new_baseline):
    """对快照与档案分别注入缺件、不完整、错误替换，逐路径分类。"""
    snapshot_id, identity = baseline['snapshot_id'], baseline['identity']
    snapshot_path = store.path('snapshots', snapshot_id)
    record_path = store.path('rehearsals', identity)
    snapshot_bytes = snapshot_path.read_bytes()
    record_bytes = record_path.read_bytes()
    findings = []
    try:
        # 快照缺件：档案壳仍可读（单文件自摘要成立），但配对路径必须 404。
        snapshot_path.unlink()
        status, _, _ = client.raw(f'rehearsals/{identity}', expect=200)
        require(status == 200, '档案单文件自摘要不应因快照缺件而失败')
        for route in (f'snapshots/{snapshot_id}', f'rehearsals/{identity}/bundle',
                      f'rehearsals/{identity}/replay'):
            findings.append(_classify(route, client, 'missing', ''))

        # 快照不完整写入（截断、空文件、半截 JSON 各跑一次）。
        for label, blob in (('truncated', snapshot_bytes[: len(snapshot_bytes) // 2]),
                            ('empty', b''),
                            ('partial-json', b'{"schema":1,"nodes":[')):
            snapshot_path.write_bytes(blob)
            for route in (f'rehearsals/{identity}/bundle', f'rehearsals/{identity}/replay'):
                found = _classify(route, client, 'incomplete', '')
                found['material'] = label
                findings.append(found)

        # 错误替换：把同名节点复建快照写到旧原件的路径下。
        swapped = client.json('snapshots', _recreated_snapshot(baseline['original'],
                                                               'node-gull-ink-swapped'))
        swapped_data = {key: value for key, value in swapped.items() if key != 'id'}
        snapshot_path.write_bytes(encode(swapped_data))
        for route in (f'snapshots/{snapshot_id}', f'rehearsals/{identity}/bundle',
                      f'rehearsals/{identity}/replay'):
            found = _classify(route, client, 'conflict', '摘要')
            found['material'] = 'same-name-replacement'
            findings.append(found)
    finally:
        snapshot_path.write_bytes(snapshot_bytes)

    # 恢复后旧档案必须立刻回到 intact，证明故障材料没有破坏原件。
    require(client.json(f'rehearsals/{identity}/replay')['matches'] is True,
            '故障恢复后旧档案未能回到可复算状态')

    try:
        # 档案自身缺件、不完整、被另一份 JSON 顶名替换。
        record_path.unlink()
        findings.append(_classify(f'rehearsals/{identity}', client, 'missing', ''))
        findings.append(_classify(f'rehearsals/{identity}/bundle', client, 'missing', ''))
        findings.append(_classify(f'rehearsals/{identity}/replay', client, 'missing', ''))

        record_path.write_bytes(record_bytes[: len(record_bytes) // 2])
        for route in (f'rehearsals/{identity}', f'rehearsals/{identity}/bundle',
                      f'rehearsals/{identity}/replay'):
            found = _classify(route, client, 'incomplete', '')
            found['material'] = 'truncated-record'
            findings.append(found)

        # 用新档案的内容顶名旧档案：单文件内容合法但摘要对不上。
        record_path.write_bytes(store.path('rehearsals', new_baseline['new_identity']).read_bytes())
        for route in (f'rehearsals/{identity}', f'rehearsals/{identity}/replay'):
            found = _classify(route, client, 'conflict', '摘要')
            found['material'] = 'record-replacement'
            findings.append(found)
    finally:
        record_path.write_bytes(record_bytes)

    require(client.json(f'rehearsals/{identity}/replay')['matches'] is True,
            '档案故障恢复后复算失败')
    return findings


def _scenario_inventory(client, store, baseline, new_baseline):
    """列表只给文件名，看似正常的列表必须逐个打开才能发现故障件。"""
    identity = baseline['identity']
    valid_identities = {identity, new_baseline['new_identity']}
    snapshot_dir = store.directory / 'snapshots'
    record_dir = store.directory / 'rehearsals'
    decoys = [snapshot_dir / 'tmp.ingest-abc', record_dir / 'tmp.ingest-xyz',
              snapshot_dir / 'README.txt']
    for decoy in decoys:
        decoy.write_text('partial write left over\n')
    corrupt_id = 'f' * 64
    corrupt = record_dir / f'{corrupt_id}.json'
    corrupt.write_bytes(b'{incomplete')
    try:
        listing = client.json('rehearsals')
        require(identity in listing['ids'], '故障注入后正常档案从列表消失')
        require(corrupt_id in listing['ids'], '64 位十六进制命名的故障件未出现在列表')
        require(all(not item.endswith('tmp.ingest-abc') for item in listing['ids']),
                '列表纳入了非 .json 的写入残留')
        # 看似正常的列表逐个核验：合法档案 intact，故障件必须按不完整归类。
        for key in listing['ids']:
            if key in valid_identities:
                require(client.json(f'rehearsals/{key}')['id'] == key,
                        '正常档案无法逐件打开')
            else:
                status, _, raw = client.call(f'rehearsals/{key}', expect=409)
                require('无法解析' in json.loads(raw)['error'],
                        '列表中的故障件未被识别为不完整')
        # 快照目录的写入残留同样不得污染快照清单。
        keys = store.keys('snapshots')
        require(baseline['snapshot_id'] in keys and all(len(k) == 64 for k in keys),
                '快照清单混入了临时写入残留')
    finally:
        corrupt.unlink(missing_ok=True)
        for decoy in decoys:
            decoy.unlink(missing_ok=True)
    return dict(listed=len(listing['ids']), quarantined=corrupt_id)


def _scenario_concurrency(client, baseline):
    """并发查询与并发相同提交期间，已发布档案保持稳定。"""
    snapshot_id, identity = baseline['snapshot_id'], baseline['identity']
    plan = baseline['plan']
    errors, seen_ids = [], set()

    def reader(step):
        try:
            if step % 3 == 0:
                bundle = client.json(f'rehearsals/{identity}/bundle')
                assert bundle['evidence']['inputs']['snapshot'] == snapshot_id
                assert bundle['snapshot']['nodes'][0]['uid'] == 'node-gull-ink-1'
            elif step % 3 == 1:
                assert client.json(f'rehearsals/{identity}/replay')['matches'] is True
            else:
                assert identity in client.json('rehearsals')['ids']
        except Exception as exc:  # 记录而不是吞掉，最后统一断言
            errors.append(exc)

    def writer():
        try:
            seen_ids.add(client.json('rehearsals', plan)['id'])
        except Exception as exc:
            errors.append(exc)

    threads = ([threading.Thread(target=reader, args=(i,)) for i in range(18)]
               + [threading.Thread(target=writer) for _ in range(6)])
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    require(not errors, f'并发访问出现异常：{errors[:1]}')
    require(seen_ids == {identity}, '并发相同提交产生了多份档案或不同标识')
    return dict(readers=18, writers=6, distinct_identities=len(seen_ids))


def _scenario_boundaries(client, store, baseline):
    """HTTP 证据边界：定位规则、未知接口、规则版本、独立离线复算。"""
    snapshot_id, identity = baseline['snapshot_id'], baseline['identity']

    # 非法标识在路由层即 400，不允许落到文件系统探测。
    status, _, raw = client.call('snapshots/zzz', expect=400)
    require('64 位十六进制' in json.loads(raw)['error'], '非法标识未被 400 拒绝')
    client.call('rehearsals/not-a-key/replay', expect=400)
    client.call('unknown-route', expect=404)

    # 构造一份"以旧规则版本合法归档"的记录：先取真实内容摘要再落盘，
    # 因此档案自摘要成立，只有规则版本边界能拒绝它。
    legacy = deepcopy(client.json(f'rehearsals/{identity}'))
    del legacy['id']
    legacy['inputs']['ruleset'] = 'perchcape-0'
    legacy_id = fingerprint(legacy)
    store.put('rehearsals', legacy_id, legacy)
    require(client.json(f'rehearsals/{legacy_id}')['id'] == legacy_id,
            '旧规则档案本身应可读，冲突只能在复算边界暴露')
    status, _, raw = client.call(f'rehearsals/{legacy_id}/replay', expect=409)
    require('规则版本' in json.loads(raw)['error'], '跨规则版本复算未被拒绝')
    # 下载边界只保证摘要与配对闭合，规则版本要到复算边界才拦截：
    # 两份材料各自摘要正确，仍不构成可复算的有效一对。
    legacy_bundle = client.json(f'rehearsals/{legacy_id}/bundle')
    require(legacy_bundle['evidence']['id'] == legacy_id,
            '旧规则档案下载件未通过自摘要，边界假设不成立')
    store.path('rehearsals', legacy_id).unlink()

    # 把下载件原样落到独立目录，仅用标准库与公开函数离线复算，
    # 不经过任何在线接口，验证从 HTTP 证据到最终试算的完整边界。
    with TemporaryDirectory(prefix='perchcape-bundle-') as download_dir:
        bundle_path = Path(download_dir) / f'perchcape-{identity[:12]}.json'
        bundle_path.write_bytes(baseline['bundle_raw'])
        report = audit_file(bundle_path, identity)

        # 离线审计必须能识别四类路径，而不只是接受好文件。
        empty_path = bundle_path.with_name('empty.json')
        empty_path.write_bytes(b'')
        try:
            audit_file(empty_path, identity)
            raise CheckFailure('空 bundle 未被离线审计拒绝')
        except AuditFailure as exc:
            require(exc.args[0] == 'incomplete', '空文件归类错误')

        missing = Path(download_dir) / 'missing.json'
        require(not missing.exists(), '缺件用例的路径意外存在')
        try:
            audit_file(missing, identity)
            raise CheckFailure('缺件 bundle 未被离线审计拒绝')
        except AuditFailure as exc:
            require(exc.args[0] == 'missing', '缺件归类错误')

        tampered = Path(download_dir) / 'tampered.json'
        swapped_bundle = json.loads(baseline['bundle_raw'])
        swapped_bundle['snapshot']['nodes'][0]['uid'] = 'node-gull-ink-offline-swap'
        tampered.write_text(json.dumps(swapped_bundle, ensure_ascii=False))
        try:
            audit_file(tampered, identity)
            raise CheckFailure('被替换的下载件未被离线审计拒绝')
        except AuditFailure as exc:
            require(exc.args[0] == 'conflict', '错误替换未归类为 conflict')

        # 能解析但结构缺件（没有 inputs/pressure）必须与无法解析区分开。
        malformed = Path(download_dir) / 'malformed.json'
        malformed.write_text(json.dumps({'evidence': {'id': identity}, 'snapshot': {}}))
        try:
            audit_file(malformed, identity)
            raise CheckFailure('结构不完整的 bundle 未被离线审计拒绝')
        except AuditFailure as exc:
            require(exc.args[0] == 'malformed', '结构不完整未归类为 malformed')
    return dict(http_checks=report['checks'], legacy_identity=legacy_id)


def run_evidence_checks():
    """在一次性临时目录中跑完全部检查，返回结构化报告。"""
    with TemporaryDirectory(prefix='perchcape-evidence-') as directory:
        store = Store(directory)
        archive = Archive(store)
        with server('127.0.0.1', 0, API(archive)) as app:
            worker = threading.Thread(target=app.serve_forever)
            worker.start()
            try:
                client = HttpClient(f'http://127.0.0.1:{app.server_port}')
                baseline = _scenario_baseline(client)
                new_baseline = _scenario_new_snapshot(client, baseline)
                faults = _scenario_fault_matrix(client, store, baseline, new_baseline)
                inventory = _scenario_inventory(client, store, baseline, new_baseline)
                concurrency = _scenario_concurrency(client, baseline)
                boundaries = _scenario_boundaries(client, store, baseline)
            finally:
                app.shutdown()
                worker.join()

    kinds = sorted({item['kind'] for item in faults})
    require(kinds == ['conflict', 'incomplete', 'missing'],
            f'故障路径覆盖不全：{kinds}')
    return {
        'workflow': 'evidence',
        'archive_identity': baseline['identity'],
        'snapshot_identity': baseline['snapshot_id'],
        'recreated_snapshot_identity': new_baseline['new_id'],
        'fault_paths': faults,
        'path_kinds': kinds,
        'inventory': inventory,
        'concurrency': concurrency,
        'offline_checks': boundaries['http_checks'],
    }
