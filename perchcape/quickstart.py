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
        require('节点撤离预演' in html and record['id'] in found, '交接入口无法发现预演')
        return {'page': '节点撤离预演', 'evidence': found}
    if kind == 'borrow':
        quay = client.request('example?sample=borrow')
        require(quay['label'] == '借位池 · 紧急清退预演', '借用示例未按名称载入')
        key = client.request('snapshots', quay)['id']
        target = dict(nodes=['gull-anchor'], wait=0)
        borrow = {
            'reclaimable': [
                {'pod': 'batch/harvest-alpha', 'impact': 'low'},
                {'pod': 'batch/harvest-beta', 'impact': 'low'},
                {'pod': 'quay/tide-mark', 'impact': 'high'},
            ],
            'caps': [
                {'namespace': 'quay', 'name': 'tide-ceiling', 'selector': {'app': 'tide'}, 'min_available': 1},
                {'namespace': 'batch', 'name': 'batch-ceiling',
                 'selector': {'app': 'harvest'}, 'max_unavailable': 2},
            ],
        }
        plain = client.request('rehearsals', dict(snapshot=key, waves=[target], pressure={}))['result']
        require(plain['status'] == 'blocked'
                and plain['waves'][0]['blocker']['code'] == 'no_placement', '无借用时本应容量阻断')
        helped = client.request('rehearsals',
                                dict(snapshot=key, waves=[target], pressure={}, borrowing=borrow))
        wave = helped['result']['waves'][0]
        facts = wave['borrowing']
        require(wave['status'] == 'completed' and facts['status'] == 'completed', '借用方案未完成本波')
        require([row['pod'] for row in facts['reclaimed']]
                == ['batch/harvest-alpha', 'batch/harvest-beta'], '清退名单不是两个低优先级副本')
        require(wave['blocker'] is None, '借用成功后不应保留阻断')
        moves = {move['pod']: move['to_node'] for move in wave['moves']}
        require(moves == {'quay/tide-pred': 'gull-cove', 'quay/beacon-0': 'gull-basin'},
                '带卷与分流替身的落点错误')
        require(facts['freed']['total'] == {'cpu': 1400, 'memory': 1792, 'slots': 2},
                '释放资源汇总错误')
        require(facts['lost_ready'] == ['batch/harvest-alpha', 'batch/harvest-beta'],
                '暂时失去的就绪副本证据不完整')
        cap_rows = {row['cap']: row for row in facts['caps']}
        require(cap_rows['quay/tide-ceiling']['after'] == 1
                and cap_rows['quay/tide-ceiling']['allowed'], '高影响服务未被影响上限保护')
        attempts = {(tuple(attempt['pods']), attempt['code']) for attempt in facts['attempts']}
        require((('quay/tide-mark',), 'impact_cap') in attempts
                and (('batch/harvest-alpha',), 'no_placement') in attempts
                and (('batch/harvest-beta',), 'no_placement') in attempts,
                '可复演尝试缺少单项清退不足与上限阻断证据')
        tight = {
            'reclaimable': [{'pod': 'quay/tide-mark', 'impact': 'high'}],
            'caps': [{'namespace': 'quay', 'name': 'tide-ceiling',
                      'selector': {'app': 'tide'}, 'min_available': 2}],
        }
        denied = client.request('rehearsals',
                                dict(snapshot=key, waves=[target], pressure={}, borrowing=tight))['result']
        require(denied['status'] == 'blocked'
                and denied['waves'][0]['blocker']['code'] == 'no_borrow_plan'
                and denied['drained'] == [], '突破影响上限的清退应被拒绝且整波撤销')
        replay = client.request(f'rehearsals/{helped["id"]}/replay')
        require(replay['matches'], '借用预演不可复算')
        return dict(reclaimed=facts['reclaimed'], moves=wave['moves'], freed=facts['freed'],
                    free_after=facts['free_after'], denied=denied['waves'][0]['blocker']['code'])
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'borrow', 'archive', 'web') if kind == 'all' else (kind,)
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
