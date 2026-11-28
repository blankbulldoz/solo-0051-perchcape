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


def cluster(side, zone, data_storage):
    """A small cluster draining into the shared node pool (pool-1, present in both)."""
    return {
        'schema': 1,
        'label': f'{side} 小集群',
        'nodes': [
            {'name': f'{side}-1', 'uid': f'node-{side}-1', 'zone': zone,
             'capacity': {'cpu': 2000, 'memory': 4096, 'slots': 4},
             'labels': {'pool': 'shore'}, 'taints': [], 'schedulable': True},
            {'name': f'{side}-2', 'uid': f'node-{side}-2', 'zone': zone,
             'capacity': {'cpu': 800, 'memory': 1024, 'slots': 2},
             'labels': {'pool': 'shore'}, 'taints': [], 'schedulable': True},
            {'name': 'pool-1', 'uid': 'node-pool-1', 'zone': '东',
             'capacity': {'cpu': 2000, 'memory': 4096, 'slots': 4},
             'labels': {'pool': 'shared'}, 'taints': [], 'schedulable': True},
        ],
        'workloads': [
            {'namespace': 'reef', 'name': 'api', 'desired': 1, 'warmup': 0},
            {'namespace': 'reef', 'name': 'data', 'desired': 1, 'warmup': 0},
        ],
        'pods': [
            {'name': 'api-0', 'namespace': 'reef', 'uid': f'pod-{side}-api-0', 'node': f'{side}-1',
             'owner': 'api', 'mode': 'managed', 'ready': True, 'labels': {'app': 'api'},
             'request': {'cpu': 1200, 'memory': 1024}, 'volumes': ['api']},
            {'name': 'data-0', 'namespace': 'reef', 'uid': f'pod-{side}-data-0', 'node': f'{side}-2',
             'owner': 'data', 'mode': 'managed', 'ready': True, 'labels': {'app': 'data'},
             'request': {'cpu': 200, 'memory': 256}, 'volumes': ['data']},
        ],
        'volumes': [
            {'namespace': 'reef', 'name': 'api', 'zones': ['东', '西'], 'storage': 'san-shared-01'},
            {'namespace': 'reef', 'name': 'data', 'zones': [zone], 'storage': data_storage},
        ],
        'budgets': [
            {'namespace': 'reef', 'name': 'api-floor', 'selector': {'app': 'api'}, 'max_unavailable': 1},
        ],
    }


def merge_rehearsal(client):
    alpha = client.request('snapshots', cluster('alpha', '东', 'san-alpha-02'))
    beta = client.request('snapshots', cluster('beta', '西', 'san-beta-07'))
    solo = {}
    for side, snap in (('alpha', alpha), ('beta', beta)):
        result = client.request('rehearsals', dict(snapshot=snap['id'], pressure={},
                                                   waves=[dict(nodes=[f'{side}-1'], wait=0)]))['result']
        solo[side] = result
    require(all(run['status'] == 'completed' for run in solo.values()), '两侧单独预演应各自通过')
    require(all(run['waves'][0]['moves'][0]['to_node'] == 'pool-1' for run in solo.values()),
            '两侧单独预演都应落向共享节点池')

    def merge(first, second, sources=None):
        return client.request('merges', dict(
            sources=sources or [dict(snapshot=alpha['id'], alias='alpha'),
                                dict(snapshot=beta['id'], alias='beta')],
            waves=[dict(nodes=[first], wait=0), dict(nodes=[second], wait=0)], pressure={}))

    alpha_first = merge('alpha:alpha-1', 'beta:beta-1')
    beta_first = merge('beta:beta-1', 'alpha:alpha-1')
    require(alpha_first['merged'] == beta_first['merged'], '相同来源应合并出相同快照')
    for record, loser in ((alpha_first, 'beta:reef/api-0'), (beta_first, 'alpha:reef/api-0')):
        waves = record['result']['waves']
        require(record['result']['status'] == 'blocked' and waves[0]['status'] == 'completed',
                '合并后先迁一波应完成、后迁一波被阻断')
        require(waves[0]['moves'][0]['to_node'] == 'pool-1', '先迁一方应占用共享节点')
        blocker = waves[1]['blocker']
        require(blocker['code'] == 'no_placement' and blocker['pod'] == loser,
                '后迁一方应因争抢同一共享目标受阻')
    require(merge('alpha:alpha-1', 'beta:beta-1')['id'] == alpha_first['id'], '重复合并应返回相同档案')
    require(client.request(f"rehearsals/{alpha_first['id']}/replay")['matches'], '合并预演应可复算')

    merged = client.request(f"snapshots/{alpha_first['merged']}")
    pods = {f"{pod['namespace']}/{pod['name']}" for pod in merged['pods']}
    require(pods == {'alpha:reef/api-0', 'alpha:reef/data-0', 'beta:reef/api-0', 'beta:reef/data-0'},
            '任一方的副本都不应被同名覆盖')
    budgets = {f"{row['namespace']}/{row['name']}" for row in merged['budgets']}
    require(budgets == {'alpha:reef/api-floor', 'beta:reef/api-floor'}, '双方预算记录都应保留')
    nodes = {node['name'] for node in merged['nodes']}
    require(nodes == {'alpha:alpha-1', 'alpha:alpha-2', 'beta:beta-1', 'beta:beta-2', 'pool-1'},
            '共享节点应只计一次容量')
    rows = {row['budget']: row for row in alpha_first['result']['availability']}
    require(set(rows) == budgets and all(row['desired'] == 1 for row in rows.values()),
            '预算应按来源分别核算')

    report = alpha_first['report']
    require({entry['node'] for entry in report['nodes']['shared']} == {'pool-1'},
            '共享节点应按 UID 归并并可追溯')
    collisions = {entry['volume']: entry['relation'] for entry in report['volumes']['name_collisions']}
    require(collisions == {'reef/api': 'shared_storage', 'reef/data': 'distinct'},
            '同名卷应区分共享存储与碰巧同名')
    shared = report['volumes']['shared_storage']
    require(len(shared) == 1 and shared[0]['storage'] == 'san-shared-01'
            and {item['source'] for item in shared[0]['volumes']} == {'alpha', 'beta'},
            '共享存储应追溯到双方来源')
    require({entry['workload'] for entry in report['workloads']['name_collisions']}
            == {'reef/api', 'reef/data'}, '同名工作负载应各自有效并列明')
    require({entry['budget'] for entry in report['budgets']['name_collisions']}
            == {'reef/api-floor'}, '同名预算应各自有效并列明')

    view = client.request('inspect', dict(snapshot=alpha_first['merged'], pod='beta:reef/data-0'))
    reasons = {row['node']: {reason['code'] for reason in row['reasons']} for row in view['candidates']}
    require('volume_zone' in reasons['pool-1'] and 'volume_zone' not in reasons['beta:beta-1'],
            '乙侧 data 卷应按自己的允许区判断目标节点')
    view = client.request('inspect', dict(snapshot=alpha_first['merged'], pod='alpha:reef/api-0'))
    require(all('volume_zone' not in {reason['code'] for reason in row['reasons']}
                for row in view['candidates']), '共享存储卷对两侧区域都应可挂载')

    skewed = deepcopy(cluster('beta', '西', 'san-beta-07'))
    skewed['volumes'][0]['zones'] = ['东']
    skew_id = client.request('snapshots', skewed)['id']
    record = merge('alpha:alpha-1', 'beta:beta-1',
                   sources=[dict(snapshot=alpha['id'], alias='alpha'), dict(snapshot=skew_id, alias='beta')])
    conflicts = record['report']['volumes']['zone_conflicts']
    require(len(conflicts) == 1 and conflicts[0]['storage'] == 'san-shared-01'
            and conflicts[0]['reconciled'] == ['东'], '共享存储允许区不一致应取交集并上报')
    zones = {f"{vol['namespace']}/{vol['name']}": vol['zones']
             for vol in client.request(f"snapshots/{record['merged']}")['volumes']}
    require(zones['alpha:reef/api'] == ['东'] and zones['beta:reef/api'] == ['东'],
            '两侧同名共享卷应使用一致的调和结果')

    defaulted = client.request('merges', dict(
        sources=[dict(snapshot=alpha['id']), dict(snapshot=beta['id'])],
        waves=[dict(nodes=['left:alpha-1'], wait=0), dict(nodes=['right:beta-1'], wait=0)], pressure={}))
    require(defaulted['result']['waves'][1]['blocker']['pod'] == 'right:reef/api-0',
            '未指定别名时应默认 left/right')
    client.request('merges', dict(sources=[dict(snapshot=alpha['id'], alias='x'),
                                         dict(snapshot=alpha['id'], alias='x')],
                                  waves=[dict(nodes=['x:alpha-1'], wait=0)]), 400)
    client.request('merges', dict(sources=[dict(snapshot=alpha['id'])],
                                  waves=[dict(nodes=['left:alpha-1'], wait=0)]), 400)
    return {'merged': alpha_first['merged'], 'archive': alpha_first['id'],
            'alpha_first': alpha_first['result']['waves'][1]['blocker']['pod'],
            'beta_first': beta_first['result']['waves'][1]['blocker']['pod'],
            'shared_storage': shared[0]['storage'], 'zone_conflicts': len(conflicts)}


def explore(client, kind):
    if kind == 'merge':
        return merge_rehearsal(client)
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
             'wave-run', 'plan', 'risk', 'archive', 'web', 'merge') if kind == 'all' else (kind,)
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
