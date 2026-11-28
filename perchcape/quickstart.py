"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import example
from .api import API, PREFIX
from .archive import Archive
from .http import server
from .store import Store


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
    if kind == 'storage':
        return _storage_workflow(client, require)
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


def _storage_workflow(client, require):
    raw = example.cove()
    snapshot_id = client.request('snapshots', raw)['id']

    def run(waves, window=None, pressure=None, payload=None):
        body = dict(snapshot=snapshot_id, waves=waves, pressure=pressure or {})
        if window is not None:
            body['window'] = window
        if payload is not None:
            body = payload
        return client.request('rehearsals', body)['result']

    wave_a = [dict(nodes=['dock-a'], wait=0)]

    # 1) 逐 Pod 单独看：独占卷 Pod 只有等待类原因，没有永久阻断。
    solo = client.request('inspect', dict(snapshot=snapshot_id, pod='cove/anchor-0'))
    blocked_rows = [row for row in solo['candidates'] if not row['eligible']]
    permanent = [row for row in blocked_rows
                 if not row.get('temporary') and not any(r['code'] == 'node_closed' for r in row['reasons'])]
    require(not permanent, '逐 Pod 候选出现了永久挂载阻断')
    require(solo['nodes'][0].get('mount_limits'), '节点未返回驱动挂载上限')

    # 2) 一起启动：区域解绑并发=1，等待串行化，但整波可完成并给出预计完工。
    together = run(wave_a)
    first = together['waves'][0]
    require(first['status'] == 'completed' and len(first['waits']) >= 2, '一起启动未体现串行解绑等待')
    detach_minutes = [event['minute'] for event in first['storage_events'] if event['kind'] == 'detach']
    require(detach_minutes == sorted(detach_minutes) and len(set(detach_minutes)) == len(detach_minutes),
            '区域解绑未按并发上限串行')
    require(together['finish_minute'] >= max(detach_minutes), '预计完工早于解绑完成')

    # 3) 永久无可用挂载点：接收节点 block 槽占满或缺驱动，独占卷又限本区。
    broken = deepcopy(raw)
    for node in broken['nodes']:
        if node['name'] == 'dock-b':
            node['mount_limits']['block'] = 1
        if node['name'] == 'dock-c':
            node['mount_limits'].pop('block')
    for volume in broken['volumes']:
        if volume['name'] in ('lockbox', 'vault'):
            volume['zones'] = ['湾东']
    broken_id = client.request('snapshots', broken)['id']
    permanent_result = client.request('rehearsals', dict(snapshot=broken_id, waves=wave_a, pressure={}))['result']
    require(permanent_result['waves'][0]['blocker']['code'] == 'no_mount_point', '未识别永久无挂载点')
    require(permanent_result['drained'] == [], '永久阻断不应撤离节点')

    # 4) 超出窗口与窗口内可区分。
    tight = run(wave_a, window=3)
    roomy = run(wave_a, window=20)
    require(tight['waves'][0]['blocker']['code'] == 'window_exceeded' and tight['within_window'] is False,
            '未识别超出维护窗口')
    require(roomy['status'] == 'completed' and roomy['within_window'] is True, '窗口内预演被误判')

    return dict(solo_temporary=True, waits=first['waits'], detach_minutes=detach_minutes,
                finish_minute=together['finish_minute'],
                permanent=permanent_result['waves'][0]['blocker']['code'],
                window=dict(tight=tight['waves'][0]['blocker']['code'], roomy=roomy['status']))


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'storage', 'archive', 'web') if kind == 'all' else (kind,)
    with TemporaryDirectory(prefix='perchcape-') as directory:
        with server('127.0.0.1', 0, API(Archive(Store(directory)))) as app:
            worker = Thread(target=app.serve_forever)
            worker.start()
            try:
                client = QuickClient(app.server_port)
                for name in names:
                    print(json.dumps({'workflow': name, 'result': explore(client, name)}, ensure_ascii=False))
            finally:
                app.shutdown()
                worker.join()
