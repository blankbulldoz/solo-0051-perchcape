"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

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
    if kind == 'topup':
        def run(waves, stress=None, boost=None, snapshot=key):
            return client.request('rehearsals', dict(snapshot=snapshot, waves=waves,
                                                     pressure=stress or {}, headroom=boost or {}))['result']

        def dominated(a, b):
            nodes = set(a) | set(b)
            less = all(b.get(n, {}).get(d, 0) <= a.get(n, {}).get(d, 0)
                       for n in nodes for d in ('cpu', 'memory', 'slots'))
            return less and a != b

        def replay(plan_data, waves, stress):
            adjusted = client.request('snapshots', plan_data['snapshot'])
            require(adjusted['id'] == plan_data['snapshot']['id'], '补量快照摘要不稳定')
            rerun = run(waves, stress, snapshot=adjusted['id'])
            require(rerun['status'] == 'completed' and rerun['waves'][0]['moves'] == plan_data['moves'],
                    '补量快照复跑结果不一致')

        stress = {'reserves': {'gull-sand': {'cpu': 1900}, 'heron-shale': {'cpu': 1900}}}
        boost = {'gull-sand': {'cpu': 2000}, 'heron-shale': {'cpu': 2000}}
        wave = run([first], stress, boost)['waves'][0]
        blocker = wave['blocker']
        require(blocker['code'] == 'no_placement' and blocker.get('candidates'), '逐 Pod 候选明细丢失')
        topups = blocker.get('topups')
        require(topups and topups['status'] == 'ok' and not topups['budget_blocked'], '补量建议缺失')
        plans = topups['plans']
        spots = sorted(tuple(sorted(p['topup'])) for p in plans)
        require(spots == [('gull-sand',), ('heron-shale',)], '单点补量落点错误')
        require(all(p['topup'][n]['cpu'] == 600 for p in plans for n in p['topup']), '最小补量计算错误')
        for item in plans:
            replay(item, [first], stress)

        spread = {'reserves': stress['reserves'] | {'tern-reed': {'cpu': 1000}}}
        wide = boost | {'tern-reed': {'cpu': 2000}}
        multi = run([first], spread, wide)['waves'][0]['blocker']['topups']['plans']
        require(len(multi) == 6 and sum(len(p['topup']) == 2 for p in multi) == 4, '跨节点补量方案缺失')
        require(not any(dominated(a['topup'], b['topup']) for a in multi for b in multi), '补量方案存在支配关系')
        for item in multi:
            replay(item, [first], spread)

        both = run([dict(nodes=['gull-ink', 'heron-shale'], wait=0)], boost={'gull-sand': {'cpu': 2000}})['waves'][0]
        marks = both['blocker'].get('topups', {})
        require(both['blocker']['code'] == 'budget' and 'estuary/beacon-min' in marks.get('budget_blocked', [])
                and marks.get('status') == 'ok', '预算卡住标记缺失')

        hardened = deepcopy(original)
        for node in hardened['nodes']:
            if node['name'] in ('gull-sand', 'heron-shale'):
                node['taints'] = ['dedicated']
        hkey = client.request('snapshots', hardened)['id']
        stuck = run([first], boost=boost, snapshot=hkey)['waves'][0]['blocker']['topups']
        require(stuck['status'] == 'hard_zone' and stuck['stuck'][0]['pod'] == 'estuary/beacon-0'
                and not stuck['plans'], '硬落区标记错误')
        client.request('rehearsals', dict(snapshot=key, waves=[first], headroom={'unknown': {}}), 400)
        return dict(plans=spots, multi=len(multi), budget=both['blocker']['topups']['budget_blocked'],
                    hard_zone=stuck['stuck'][0]['pod'])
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
             'wave-run', 'plan', 'topup', 'risk', 'archive', 'web') if kind == 'all' else (kind,)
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
