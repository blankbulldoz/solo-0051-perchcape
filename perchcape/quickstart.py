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
    if kind == 'web':
        html = client.request('/', api=False)
        client.request('/app.js', api=False)
        client.request('/style.css', api=False)
        record = plan(first)
        found = client.request('rehearsals')['ids']
        require('节点撤离预演' in html and '换代预演' in html and record['id'] in found, '交接入口无法发现预演')
        return {'page': '节点撤离预演', 'evidence': found}
    if kind == 'generation':
        demo = client.request('example/crossover')
        skey = client.request('snapshots', demo['snapshot'])['id']
        plan = demo['generation']

        def run(body):
            return client.request('generations', dict(snapshot=skey, **body))

        done = run(plan)
        result = done['result']
        require(result['status'] == 'completed', '换代预演应完成')
        assess = {row['workload']: row for row in result['assessment']}
        require(assess['crossing/beacon']['pools'][0]['status'] == 'ready', 'beacon 应可随首批迁走')
        gates = assess['crossing/sounder']['pools'][0]['gates']
        require(gates and gates[0]['code'] == 'component', 'sounder 应因节点组件受阻')
        gates = assess['crossing/relay']['pools'][0]['gates']
        require(gates and gates[0]['code'] == 'image', 'relay 应因镜像架构受阻')
        volumes = assess['crossing/beacon']['pools'][0]['volumes']
        require(volumes == [{'volume': 'crossing/soundings', 'zones': ['河东'], 'ok': True}], '评估应带上卷落区')
        batches = result['batches']
        require([batch['status'] for batch in batches] == ['completed'] * 3, '三批应全部完成')
        moves = {pod['pod']: pod['to_node'] for batch in batches for step in batch['steps'] for pod in step['pods']}
        require(moves['crossing/sounder-0'] == 'plover-bar' and moves['crossing/sounder-1'] == 'plover-bar',
                'sounder 应落在补齐组件的节点')
        require(batches[1]['patched'] == [{'node': 'plover-bar', 'components': {'csi': 2}}], '补丁记录不符')
        require([entry['node'] for entry in batches[2]['retired']] == ['kite-dune', 'kite-foam', 'kite-marsh'],
                '退役记录不符')
        require(batches[0]['margin'] == {'cpu': 6700, 'memory': 11904, 'slots': 17}, '首批后旧池余量不符')
        require(result['rollback_margin'] == {'cpu': 1600, 'memory': 2816, 'slots': 4}
                and result['rollback_nodes'] == ['kite-cove'], '可退回旧池余量不符')
        require([row['workload'] for row in result['held']] == ['crossing/relay'], '暂留工作负载不符')
        require(result['end_minute'] == 12, '换代时间线不符')
        early = deepcopy(plan)
        early['batches'][1]['move'] = [{'workload': 'crossing/sounder', 'to': 'g2-arm'}]
        del early['batches'][2]['move']
        blocked = run(early)['result']
        held = blocked['batches'][1]['blocker']
        require(held['code'] == 'compat' and held['held'][0]['gates'][0]['code'] == 'component'
                and blocked['batches'][2]['status'] == 'skipped', '补丁同批不应放行，须先补齐节点组件')
        image = deepcopy(plan)
        image['batches'][0]['move'].append({'workload': 'crossing/relay', 'to': 'g2-arm'})
        held = run(image)['result']['batches'][0]['blocker']
        require(held['code'] == 'compat' and held['held'][0]['gates'][0]['code'] == 'image', '须先准备新镜像')
        cut = deepcopy(plan)
        cut['batches'][1]['patch']['kite-cove'] = {'csi': 2}
        breaker = run(cut)['result']['batches'][1]['blocker']
        require(breaker['code'] == 'compat_break' and breaker['held'][0]['workload'] == 'crossing/relay',
                '升级旧节点组件不应切断兼容路径')
        floor = deepcopy(plan)
        floor['rollback_floor'] = {'cpu': 1700}
        halted = run(floor)['result']
        require(halted['batches'][2]['blocker']['code'] == 'rollback_floor', '旧池余量不足应停住')
        occupied = deepcopy(plan)
        occupied['batches'][2]['retire'].append('kite-cove')
        require(run(occupied)['result']['batches'][2]['blocker']['code'] == 'retire_occupied',
                '退役仍有托管 Pod 的节点应停住')
        broken = deepcopy(plan)
        broken['matrix']['pools'][0]['nodes'].append('unknown-node')
        error = client.request('generations', dict(snapshot=skey, **broken), 400)['error']
        require('未知节点' in error, '矩阵引用闭合校验失效')
        repeat = run(plan)
        replay = client.request(f'generations/{done["id"]}/replay')
        bundle = client.request(f'generations/{done["id"]}/bundle')
        require(repeat['id'] == done['id'] and replay['matches']
                and bundle['snapshot']['label'] == demo['snapshot']['label'], '换代档案不一致或不可复算')
        client.request(f'generations/{"d" * 64}/replay', status=404)
        return {'id': done['id'], 'margin': result['rollback_margin'],
                'held': [row['workload'] for row in result['held']], 'matches': replay['matches']}
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web', 'generation') if kind == 'all' else (kind,)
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
