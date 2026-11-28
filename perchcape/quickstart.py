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
    if kind == 'commitments':
        overlap = {'commitments': [
            {'case': 'case-a', 'node': 'gull-sand', 'start': 0, 'end': 3, 'cpu': 1800},
            {'case': 'case-b', 'node': 'gull-sand', 'start': 2, 'end': 6, 'memory': 3800},
        ]}
        view = client.request('inspect', dict(snapshot=key, pressure=overlap, moment=2))
        row = next(item for item in view['nodes'] if item['name'] == 'gull-sand')
        require(row['overlaps'] == [{'cases': ['case-a', 'case-b'], 'end': 3, 'start': 2}]
                and {item['case'] for item in row['commitments']} == {'case-a', 'case-b'},
                '重叠范围或生效案子未在余量检查中给出')
        require(row['free']['cpu'] == 100 and row['free']['memory'] == 88, '承诺未按资源维度分别扣减')
        expired = client.request('inspect', dict(snapshot=key, pressure=overlap, moment=3))
        expired_row = next(item for item in expired['nodes'] if item['name'] == 'gull-sand')
        require(expired_row['overlaps'] == [] and expired_row['reserve']['cpu'] == 0, '过期承诺留下幽灵占用')
        extended = {'commitments': [
            dict(overlap['commitments'][0], end=5), overlap['commitments'][1],
        ]}
        extended_view = client.request('inspect', dict(snapshot=key, pressure=extended, moment=3))
        extended_row = next(item for item in extended_view['nodes'] if item['name'] == 'gull-sand')
        require(extended_row['reserve']['cpu'] == 1800
                and extended_row['overlaps'] == [{'cases': ['case-a', 'case-b'], 'end': 5, 'start': 3}],
                '延长窗口后后续分钟的诊断未同步改变')
        cancel = client.request('inspect', dict(snapshot=key, pressure={'commitments': [
            dict(overlap['commitments'][0], withdrawn=True), overlap['commitments'][1]]}, moment=2))
        canceled_row = next(item for item in cancel['nodes'] if item['name'] == 'gull-sand')
        require(canceled_row['reserve']['cpu'] == 0 and len(canceled_row['withdrawn_commitments']) == 1,
                '撤回承诺未释放余量')
        blocking = {'commitments': [
            {'case': 'case-a', 'node': 'gull-sand', 'start': 0, 'end': 10, 'cpu': 2000},
            {'case': 'case-b', 'node': 'heron-shale', 'start': 0, 'end': 10, 'cpu': 2000},
        ]}
        record = plan(first, stress=blocking)
        blocked = record['result']
        blocker = blocked['waves'][0]['blocker']
        evidence = blocker.get('commitment_overlaps', [])
        require(blocker['code'] == 'no_placement' and evidence
                and {item['node'] for item in evidence} >= {'gull-sand', 'heron-shale'},
                '重试诊断未带出承诺重叠证据')
        adjacent = {'commitments': [
            {'case': 'win-1', 'node': 'heron-shale', 'start': 0, 'end': 1, 'cpu': 100},
            {'case': 'win-2', 'node': 'heron-shale', 'start': 1, 'end': 9, 'cpu': 100},
        ]}
        completed = plan(first, stress=adjacent)['result']
        facts = completed['waves'][0]['commitments'][0]
        require(completed['status'] == 'completed' and facts['cases'] == ['win-1']
                and facts['overlaps'] == [], '相邻窗口的余量未被重复使用')
        replay = client.request(f'rehearsals/{record["id"]}/replay')
        require(replay['matches'], '含承诺的预演无法复算')
        return dict(overlap=row['overlaps'], blocker=evidence, adjacent=facts['cases'])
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
             'wave-run', 'plan', 'risk', 'commitments', 'archive', 'web') if kind == 'all' else (kind,)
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
