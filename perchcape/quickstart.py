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
    if kind == 'preparation':
        tideway = {
            'schema': 1, 'label': '潮道 · 复制准备',
            'nodes': [dict(name=f'east-{n}', uid=f'node-east-{n}', zone='东岸',
                           capacity={'cpu': 4000, 'memory': 8192, 'slots': 8},
                           labels={'pool': 'east'}, taints=[], schedulable=False) for n in (1, 2, 3)]
                     + [dict(name=f'west-{n}', uid=f'node-west-{n}', zone='西岸',
                             capacity={'cpu': 4000, 'memory': 8192, 'slots': 8},
                             labels={'pool': 'west'}, taints=[], schedulable=True) for n in (1, 2)],
            'workloads': [dict(namespace='app', name='shared', desired=2, warmup=3),
                          dict(namespace='app', name='stack', desired=1, warmup=0),
                          dict(namespace='app', name='lone', desired=1, warmup=0)],
            'pods': [dict(name='shared-0', namespace='app', uid='pod-shared-0', node='east-1', owner='shared',
                          mode='managed', ready=True, labels={'app': 'shared'},
                          request={'cpu': 200, 'memory': 256}, volumes=['payload']),
                     dict(name='shared-1', namespace='app', uid='pod-shared-1', node='east-2', owner='shared',
                          mode='managed', ready=True, labels={'app': 'shared'},
                          request={'cpu': 200, 'memory': 256}, volumes=['payload']),
                     dict(name='stack-0', namespace='app', uid='pod-stack-0', node='east-1', owner='stack',
                          mode='managed', ready=True, labels={'app': 'stack'},
                          request={'cpu': 200, 'memory': 256}, volumes=['seg-a', 'seg-b']),
                     dict(name='lone-0', namespace='app', uid='pod-lone-0', node='east-3', owner='lone',
                          mode='managed', ready=True, labels={'app': 'lone'},
                          request={'cpu': 200, 'memory': 256}, volumes=['locked'])],
            'volumes': [dict(namespace='app', name=name, zones=['东岸'])
                        for name in ('payload', 'seg-a', 'seg-b', 'locked', 'logs')],
            'budgets': [dict(namespace='app', name='shared-floor', selector={'app': 'shared'}, min_available=1)],
        }
        sid = client.request('snapshots', tideway)['id']
        replication = {
            'volumes': [dict(volume='app/payload', zones=['西岸'], minutes=6),
                        dict(volume='app/seg-a', zones=['西岸'], minutes=9),
                        dict(volume='app/seg-b', zones=['西岸'], minutes=5)],
            'slots': {'西岸': 1},
            'existing': [dict(volume='app/logs', zone='西岸', remaining=4)],
        }

        def prepare(*waves, window=40):
            return client.request('preparations', dict(snapshot=sid, window=window, waves=list(waves),
                                                       replication=replication))

        waves = [dict(nodes=['east-1'], wait=24), dict(nodes=['east-2'], wait=6), dict(nodes=['east-3'], wait=0)]
        base = prepare(*waves)
        result = base['result']
        order = [(task['volume'], task['start'], task['finish']) for task in result['order']]
        require(order == [('app/payload', 4, 10), ('app/seg-a', 10, 19), ('app/seg-b', 19, 24)],
                '复制顺序未按整组放行编排')
        pods = {entry['pod']: entry for entry in result['pods']}
        require(pods['app/shared-0']['ready_at'] == 10 and pods['app/shared-1']['ready_at'] == 10,
                '共享卷应一次复制双方放行')
        require(pods['app/stack-0']['ready_at'] == 24, '多卷 Pod 应等全部卷备妥')
        require(pods['app/lone-0']['decided_by'] == 'zone', '未声明目标区应归因落区')
        require([wave['status'] for wave in result['waves']] == ['completed', 'completed', 'blocked'],
                '逐波可用性不符合复制进度')
        require(result['waves'][2]['decided_by'] == 'zone', '落区受限归因错误')
        slotted = prepare(dict(nodes=['east-1'], wait=10))['result']['waves'][0]
        require(slotted['decided_by'] == 'slots' and slotted['earliest'] == 24, '复制槽受限归因错误')
        budgeted = prepare(dict(nodes=['east-1'], wait=24), dict(nodes=['east-2'], wait=2))['result']['waves'][1]
        require(budgeted['decided_by'] == 'budget' and budgeted['earliest'] == 27, '预算受限归因错误')
        narrowed = prepare(dict(nodes=['east-1'], wait=24), window=12)['result']
        require(len(narrowed['order']) == 1
                and {e['pod']: e for e in narrowed['pods']}['app/stack-0']['decided_by'] == 'slots',
                '窗口内备不妥的复制不应占用槽位')
        grants = result['grants']
        run = client.request('rehearsals', dict(snapshot=sid, waves=waves[:2], grants=grants))
        moved = {move['pod']: move['to_node'] for move in run['result']['waves'][0]['moves']}
        require(run['result']['status'] == 'completed' and moved['app/shared-0'].startswith('west'),
                '复制许可未接入撤离预演')
        replay = client.request(f"rehearsals/{run['id']}/replay")
        preplay = client.request(f"preparations/{base['id']}/replay")
        repeat = prepare(*waves)
        require(replay['matches'] and preplay['matches'] and repeat['id'] == base['id'],
                '准备单或预演不可独立重演')
        broken = client.request('preparations', dict(snapshot=sid, window=40, waves=waves, replication={
            'volumes': [dict(volume='app/payload', zones=['东岸'], minutes=3)], 'slots': {'东岸': 1}}), 400)
        require('已在许可中' in broken['error'], '重复落区应被拒绝')
        return {'id': base['id'], 'order': order, 'grants': len(grants)}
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
             'wave-run', 'plan', 'risk', 'archive', 'preparation', 'web') if kind == 'all' else (kind,)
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
