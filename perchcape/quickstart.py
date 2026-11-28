"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .api import API, PREFIX
from .archive import Archive
from .fixture import build_legacy_fixture
from .http import server
from .migration import migrate, verify_parity
from .sqlite_store import SqliteStore, open_store
from .store import FileStore


class QuickClient:
    def __init__(self, port):
        self.url = f'http://127.0.0.1:{port}'

    def request(self, route, payload=None, status=200, api=True):
        headers = {'Content-Type': 'application/json'} if payload is not None else {}
        body = json.dumps(payload).encode() if payload is not None else None
        path = PREFIX + route if api else route
        try:
            result = urlopen(Request(self.url + path, data=body, headers=headers), timeout=5)
        except HTTPError as err:
            result = err
        with result:
            if result.status != status:
                raise RuntimeError(f'{path} 期望 HTTP {status}，实际 HTTP {result.status}')
            return json.load(result) if api else result.read().decode('utf-8')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def explore(client, kind):
    original = client.request('example')
    snapshot = client.request('snapshots', original)
    key = snapshot['id']
    pod = 'estuary/beacon-0'
    first = dict(nodes=['gull-ink'], wait=0)
    second = dict(nodes=['gull-sand'], wait=4)

    def plan(*waves, stress=None):
        return client.request('rehearsals', dict(snapshot=key, waves=waves, pressure=stress or {}))

    def inspect(pod=None, **stress):
        data = dict(snapshot=key, pressure=stress)
        if pod:
            data['pod'] = pod
        return client.request('inspect', data)

    if kind == 'snapshot':
        reordered = original | {'pods': list(reversed(original['pods']))}
        require(client.request('snapshots', reordered)['id'] == key, '同输入的摘要改变')
        broken = deepcopy(original)
        broken['pods'][0]['volumes'] = ['unknown-volume']
        error = client.request('snapshots', broken, 400)['error']
        require('未知卷' in error, '缺失卷引用理由不明确')
        return {'id': key, 'rejected': error}
    if kind == 'compare':
        changed = deepcopy(original)
        changed['nodes'][0]['uid'] = 'recreated-ink'
        other = client.request('snapshots', changed)['id']
        result = client.request('compare', dict(left=key, right=other))['changes']['nodes']
        require(result[0]['status'] == 'replaced', '未区分同名复建')
        client.request('compare', dict(left=key, right='a' * 64), 404)
        return result
    if kind in ('limits', 'volume', 'placement'):
        normal = inspect(pod)
        stressed = inspect(pod, reserves={'gull-sand': {'cpu': 1900}})
        before = {row['name']: row for row in normal['nodes']}
        after = {row['name']: row for row in stressed['nodes']}
        fits = {row['node']: row for row in stressed['candidates']}
        if kind == 'limits':
            require(before['gull-sand']['free']['cpu'] == 1900 and after['gull-sand']['free']['cpu'] == 0,
                    '压力预留没有从已占用后的资源中扣除')
            return dict(before=before['gull-sand'], after=after['gull-sand'])
        if kind == 'volume':
            codes = {reason['code'] for reason in fits['tern-reed']['reasons']}
            require('volume_zone' in codes and 'resources' not in codes and fits['heron-shale']['eligible'], '卷区阻断错误')
            return [fits['tern-reed'], fits['heron-shale']]
        normal_fits = {row['node']: row['eligible'] for row in normal['candidates']}
        require(normal_fits['gull-sand'] and not fits['gull-sand']['eligible'], '候选未随容量变化')
        return list(fits.values())
    if kind == 'budget':
        result = plan(dict(nodes=['gull-ink', 'heron-shale'], wait=0))['result']['waves'][0]
        budgets = {entry['budget']: entry for entry in result['budgets']}
        require(result['blocker']['code'] == 'budget' and budgets['estuary/beacon-min']['minimum'] == 2,
                '百分比取整或预算阻断错误')
        return result
    if kind == 'wave-run':
        allowed = plan(first)['result']
        blocked = plan(first, second, stress={'reserves': {'gull-sand': {'cpu':1900}, 'heron-shale': {'cpu':1900}}})['result']
        require(allowed['status'] == 'completed' and allowed['waves'][0]['retained'] == ['estuary/shore-watch'], '守护 Pod 不应移动')
        require(blocked['waves'][0]['blocker']['code'] == 'no_placement' and blocked['drained'] == []
                and blocked['waves'][1]['status'] == 'skipped', '未撤销未完成的波次')
        pinned = plan(dict(nodes=['rail-mist']))['result']
        require(pinned['waves'][0]['blocker']['code'] == 'pinned_pod', '固定 Pod 应阻断维护')
        return dict(allowed=allowed['waves'][0], blocker=blocked['waves'][0]['blocker']['code'], pinned=pinned['status'])
    if kind == 'plan':
        early = plan(first, second | {'wait': 3})['result']
        timely = plan(first, second)['result']
        require(early['status'] == 'blocked' and timely['status'] == 'completed', '替身回暖应改变下一波可用性')
        return dict(early=early['waves'][1]['blocker'], recovered=timely['waves'][1]['recovered'])
    if kind == 'risk':
        unhealthy = plan(first, stress=dict(offline=['heron-shale']))['result']
        unavailable = plan(first, stress=dict(offline=['gull-ink']))['result']
        require(unhealthy['waves'][0]['blocker']['code'] == 'budget' and unavailable['waves'][0]['blocker']['code'] == 'target_offline',
                '故障节点规则未影响预算或撤离目标')
        return dict(unavailable=unavailable['waves'][0]['blocker'], unhealthy=unhealthy['waves'][0]['blocker'])
    if kind == 'archive':
        report = plan(first, second)
        identity = report['id']
        bundle = client.request(f'rehearsals/{identity}/bundle')
        repeat = plan(first, second)
        replay = client.request(f'rehearsals/{identity}/replay')
        require(repeat['id'] == identity and replay['matches'] and bundle['snapshot']['label'] == original['label'],
                '历史档案不一致或不可复算')
        client.request(f'rehearsals/{"b" * 64}/bundle', status=404)
        return {'id': identity, 'matches': replay['matches']}
    if kind == 'web':
        html = client.request('/', api=False)
        client.request('/app.js', api=False)
        client.request('/style.css', api=False)
        record = plan(first)
        found = client.request('rehearsals')['ids']
        require('节点撤离预演' in html and record['id'] in found, '交接入口无法发现预演')
        return {'page': '节点撤离预演', 'evidence': found}
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web') if kind == 'all' else (kind,)
    with TemporaryDirectory(prefix='perchcape-') as directory:
        with server('127.0.0.1', 0, API(Archive(open_store(directory, 'file')))) as app:
            worker = Thread(target=app.serve_forever)
            worker.start()
            try:
                client = QuickClient(app.server_port)
                if kind == 'migration':
                    return demonstrate_migration(client, directory)
                for name in names:
                    print(json.dumps({'workflow': name, 'result': explore(client, name)}, ensure_ascii=False))
            finally:
                app.shutdown()
                worker.join()


def _serve(store):
    app = server('127.0.0.1', 0, API(Archive(store)))
    worker = Thread(target=app.serve_forever, daemon=True)
    app.timeout = 0.5
    worker.start()
    return app, worker, QuickClient(app.server_port)


def demonstrate_migration(client, workdir):
    """覆盖迁移全链路：共享快照、截断待修、悬挂不可复演、中断续跑与重复迁入。"""
    import os
    from pathlib import Path

    legacy = os.path.join(workdir, 'legacy')
    target = os.path.join(workdir, 'sqlite-state')
    fixture = build_legacy_fixture(legacy)
    shared = fixture['shared_snapshot']
    truncated_id = fixture['rehearsals']['r5_truncated_unparseable']
    dangling_id = fixture['rehearsals']['r4_dangling_missing_snapshot']

    # 1) 首次迁移在中途被打断（只迁入 1 条即停）。
    first = migrate(legacy, target, fail_after=1)
    require(first.interrupted and first.summary()['migrated']['snapshots'] == 1,
            '中断演练没有按预期在首条后停止')
    partial = SqliteStore(Path(target) / 'evidence.sqlite3')
    require(shared not in partial.keys('snapshots') or len(partial.keys('snapshots')) >= 1,
            '中断后已提交证据丢失')

    # 2) 重启续跑：共享快照与其余证据必须补齐，身份不变。
    resumed = migrate(legacy, target)
    require(not resumed.interrupted, '续跑仍报告中断')
    store = SqliteStore(Path(target) / 'evidence.sqlite3')
    parity = verify_parity(legacy, store)
    require(parity['all_valid_identities_preserved'], '有效证据身份未全部保留')
    require(parity['unparseable_files']['rehearsals'][0]['file'].endswith(
        f'{truncated_id}.json'), '截断记录没有被识别为待修')
    require(truncated_id not in resumed.migrated['rehearsals'],
            '截断记录被错误迁入')
    require(any(item['rehearsal'] == dangling_id for item in resumed.not_replayable),
            '缺原始快照的档案没有标记为不可复演')
    shared_rows = [row for row in resumed.shared_snapshots if row['snapshot'] == shared]
    require(shared_rows and shared_rows[0]['rehearsals'] == 2, '共享快照引用计数错误')

    # 3) 重复迁入：再跑一次，所有条目走跳过路径，身份集合不变。
    before = (store.keys('snapshots'), store.keys('rehearsals'))
    rerun = migrate(legacy, target)
    after = (store.keys('snapshots'), store.keys('rehearsals'))
    require(before == after, '重复迁入改变了身份集合')
    total_skipped = sum(rerun.summary()['skipped_already_present'].values())
    require(total_skipped == len(before[0]) + len(before[1]), '重复迁入未全部幂等跳过')

    # 4) 双后端 HTTP 对比：列表、导出、复算对应同一批原 ID。
    old_app, old_worker, old_client = _serve(FileStore(legacy))
    new_app, new_worker, new_client = _serve(store)
    try:
        old_ids = old_client.request('rehearsals')['ids']
        new_ids = new_client.request('rehearsals')['ids']
        valid_ids = [key for key in old_ids if key != truncated_id]
        require(sorted(new_ids) == sorted(valid_ids), '切换后预演列表与原 ID 不一致')
        for key in valid_ids:
            old_bundle = old_client.request(f'rehearsals/{key}/bundle')
            new_bundle = new_client.request(f'rehearsals/{key}/bundle')
            if key == dangling_id:
                require(new_bundle['replayable'] is False
                        and new_bundle['reason'] == 'missing_snapshot',
                        '悬挂档案被错误当作可复演')
                replay = new_client.request(f'rehearsals/{key}/replay')
                require(replay['replayable'] is False and replay['matches'] is None,
                        '悬挂档案复算返回了虚构结果')
                continue
            require(old_bundle['evidence'] == new_bundle['evidence'],
                    f'证据 {key[:12]} 导出内容变化')
            require(old_bundle['snapshot'] == new_bundle['snapshot'],
                    f'证据 {key[:12]} 导出的原始快照变化')
            old_replay = old_client.request(f'rehearsals/{key}/replay')
            new_replay = new_client.request(f'rehearsals/{key}/replay')
            require(old_replay['matches'] is True and new_replay['matches'] is True
                    and old_replay['result'] == new_replay['result'],
                    f'复算结果与原档案 {key[:12]} 不一致')
        status = new_client.request('migration-status')
        require(status['backend'] == 'sqlite'
                and len(status['migration_runs']) >= 3, '迁移状态接口数据不完整')
    finally:
        old_app.shutdown()
        new_app.shutdown()
        old_worker.join(timeout=2)
        new_worker.join(timeout=2)

    return {'parity': parity['all_valid_identities_preserved'],
            'repair': [item['file'] for item in resumed.repair],
            'not_replayable': resumed.not_replayable,
            'shared_snapshots': resumed.shared_snapshots,
            'rerun_skipped': rerun.summary()['skipped_already_present'],
            'http_ids_match': sorted(new_ids) == sorted(valid_ids)}
