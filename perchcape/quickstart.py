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
    if kind == 'zones':
        def node(name, zone, taints=None):
            return dict(name=name, uid=f'node-{name}-1', zone=zone,
                        capacity=dict(cpu=2000, memory=2048, slots=4),
                        labels={'pool': 'shore'}, taints=taints or [], schedulable=True)

        def pod(name, node_name, app):
            return dict(name=name, namespace='tide', uid=f'pod-{name}-1', node=node_name, owner=app,
                        mode='managed', ready=True, labels={'app': app}, request=dict(cpu=400, memory=512),
                        node_selector={'pool': 'shore'}, volumes=[])

        def rehearse(snap, *waves, stress=None):
            key = client.request('snapshots', snap)['id']
            return client.request('rehearsals', dict(snapshot=key, waves=waves, pressure=stress or {}))

        zoned = dict(schema=1, label='分区保底演练',
                     nodes=[node('east-1', '河东'), node('east-2', '河东'),
                            node('west-1', '河西'), node('west-2', '河西', ['dedicated'])],
                     workloads=[dict(namespace='tide', name='sounder', desired=3, warmup=3)],
                     pods=[pod('sounder-0', 'east-1', 'sounder'), pod('sounder-1', 'east-2', 'sounder'),
                           pod('sounder-2', 'west-1', 'sounder')],
                     volumes=[],
                     budgets=[dict(namespace='tide', name='sounder-global', selector={'app': 'sounder'}, min_available=2),
                              dict(namespace='tide', name='sounder-zones', selector={'app': 'sounder'},
                                   min_available=2, zone_min_available=1)])
        # 总数通过但区域失败：旧预算放行，分区保底阻断；河西没有兼容落点，属持久失衡
        record = rehearse(zoned, dict(nodes=['west-1'], wait=0))
        blocked = record['result']
        rows = {entry['budget']: entry for entry in blocked['waves'][0]['budgets']}
        west = {entry['zone']: entry for entry in rows['tide/sounder-zones']['zones']}
        require(blocked['waves'][0]['blocker'] == {'code': 'budget', 'budgets': ['tide/sounder-zones']}
                and rows['tide/sounder-global']['allowed'] and 'zones' not in rows['tide/sounder-global']
                and west['河西']['after'] == 0 and not west['河西']['met']
                and west['河西']['gap'] == 'persistent' and 'warming' not in west['河西'],
                '总数通过但区域失败的持久失衡判定错误')
        # 原档案可复算，且能直接看出失败是持久失衡而非暂时空档
        replay = client.request(f'rehearsals/{record["id"]}/replay')
        bundle = client.request(f'rehearsals/{record["id"]}/bundle')
        archived = {entry['zone']: entry for row in bundle['evidence']['result']['waves'][0]['budgets']
                    if row['budget'] == 'tide/sounder-zones' for entry in row['zones']}
        require(replay['matches'] and archived['河西']['gap'] == 'persistent',
                '分区失败档案不可复算或未记录失衡形态')
        # 保留所有旧预算的结果：只有旧预算时同一波次可推进，证据形态不变
        legacy = deepcopy(zoned)
        legacy['budgets'] = [b for b in zoned['budgets'] if 'zone_min_available' not in b]
        passed = rehearse(legacy, dict(nodes=['west-1'], wait=0))['result']
        require(passed['status'] == 'completed'
                and all('zones' not in entry for wave in passed['waves'] for entry in wave['budgets'])
                and all('from_zone' not in move for wave in passed['waves'] for move in wave['moves']),
                '旧预算的结果或证据形态发生改变')
        # 允许跨区迁移却仍能满足分区最低值：河东 → 河西，源区保底仍满足
        cross = rehearse(zoned, dict(nodes=['east-1'], wait=0), stress={'reserves': {'east-2': {'cpu': 1300}}})['result']
        move = cross['waves'][0]['moves'][0]
        zrows = {entry['zone']: entry for entry in cross['waves'][0]['budgets']
                 if entry['budget'] == 'tide/sounder-zones' for entry in entry['zones']}
        require(cross['status'] == 'completed' and move['from_zone'] == '河东' and move['to_zone'] == '河西'
                and zrows['河东']['after'] == 1 and zrows['河东']['allowed']
                and zrows['河西']['incoming'] == [{'pod': 'tide/sounder-0', 'ready_at': 3}],
                '跨区迁移或分区保底核算错误')
        # 上一波落入新区的替身回暖前不提供就绪额度：河西是暂时空档，随另一波等待恢复
        drift = dict(schema=1, label='回暖中的分区',
                     nodes=[node('east-1', '河东'), node('east-2', '河东'),
                            node('west-1', '河西'), node('west-2', '河西')],
                     workloads=[dict(namespace='tide', name='drifter', desired=3, warmup=3)],
                     pods=[pod('drifter-0', 'east-1', 'drifter'), pod('drifter-1', 'west-1', 'drifter'),
                           pod('drifter-2', 'east-2', 'drifter')],
                     volumes=[],
                     budgets=[dict(namespace='tide', name='drifter-zones', selector={'app': 'drifter'},
                                   min_available=1, zone_min_available=1)])
        reserves = {'reserves': {'east-2': {'cpu': 1300}, 'west-1': {'cpu': 1300}}}
        first_wave = dict(nodes=['east-1'], wait=0)
        early = rehearse(drift, first_wave, dict(nodes=['west-1'], wait=0), stress=reserves)['result']
        gap = {entry['zone']: entry for entry in early['waves'][1]['budgets'][0]['zones']}['河西']
        require(early['waves'][0]['moves'][0]['to_zone'] == '河西'
                and early['waves'][1]['blocker']['code'] == 'budget'
                and gap['gap'] == 'temporary' and gap['warming'] == ['tide/drifter-0'],
                '未回暖替身不应为任何分区提供就绪额度')
        timely = rehearse(drift, first_wave, dict(nodes=['west-1'], wait=3), stress=reserves)['result']
        require(timely['status'] == 'completed', '随另一波等待回暖的分区应可推进')
        return dict(persistent=west['河西']['gap'], cross=f"{move['from_zone']}→{move['to_zone']}",
                    legacy=passed['status'], warming=gap['warming'], recovered=timely['status'])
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
             'wave-run', 'plan', 'risk', 'zones', 'archive', 'web') if kind == 'all' else (kind,)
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
