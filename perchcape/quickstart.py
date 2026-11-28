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
    if kind == 'switch':
        return switch(client, key, original)
    if kind == 'web':
        html = client.request('/', api=False)
        client.request('/app.js', api=False)
        client.request('/style.css', api=False)
        record = plan(first)
        found = client.request('rehearsals')['ids']
        require('节点撤离预演' in html and record['id'] in found, '交接入口无法发现预演')
        return {'page': '节点撤离预演', 'evidence': found}
    raise RuntimeError(f'未知示例 {kind}')


def switch(client, key, original):
    """Continue a half-run plan on a re-sampled cluster and inherit only evidence."""
    from .example import resume_sample
    successor = client.request('snapshots', resume_sample())['id']
    plan = [dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=4),
            dict(nodes=['tern-reed'], wait=4)]
    previous = client.request('rehearsals', dict(snapshot=key, waves=plan, pressure={}))
    held = client.request('continuations', dict(snapshot=successor, previous=previous['id']))
    require(held['status'] == 'needs_decision' and held['decisions_required'] == [2],
            '被否决的完成记录没有要求显式处置')
    heals = client.request('continuations',
                           dict(snapshot=successor, previous=previous['id'],
                                decisions={'2': 'retry'}))
    drops = client.request('continuations',
                           dict(snapshot=successor, previous=previous['id'],
                                decisions={'2': 'drop'}))
    inherited = heals['result']['inheritance']
    require(inherited['inherited'] == [1] and inherited['rejected'] == [2]
            and inherited['drained'] == ['gull-ink'], '继承判定或已撤离节点不正确')
    confirmed = {row['pod']: row for row in inherited['confirmed']}
    require(confirmed['estuary/beacon-0']['uid'] == 'pod-beacon-0-2'
            and confirmed['estuary/beacon-0']['ready']
            and set(confirmed['estuary/beacon-0']['volumes']) == {'soundings', 'tide-gauge'}
            and confirmed['estuary/sounder-0']['request'] == {'cpu': 450, 'memory': 512},
            '实际快照的替身容量、卷或就绪状态没有被继承')
    first = heals['result']['waves'][0]
    require(first['status'] == 'inherited' and first['origin'] == 'previous'
            and all(move['inherited'] and move['ready_at'] is None for move in first['moves']),
            '已完成的迁移被重新计划')
    require(heals['result']['waves'][1]['status'] == 'completed'
            and heals['result']['waves'][1]['origin'] == 'previous'
            and heals['result']['waves'][1]['moves'],
            '重试的波次没有按新快照再次撤离')
    reasons = {reason['code'] for entry in inherited['waves'] for reason in entry['reasons']}
    require({'node_replaced', 'managed_pods_present', 'still_on_source'} <= reasons,
            '被否决波次的证据缺口没有逐项说明')
    require(drops['result']['waves'][1]['status'] == 'dropped'
            and drops['result']['status'] == 'completed'
            and drops['result']['drained'] == ['gull-ink', 'tern-reed'],
            '放弃被否决波次后未继续剩余波次')
    for record in (heals, drops):
        replay = client.request(f'rehearsals/{record["id"]}/replay')
        bundle = client.request(f'rehearsals/{record["id"]}/bundle')
        require(replay['matches'] and replay['result'] == record['result'],
                '续跑档案不能仅凭两份输入复算')
        require(bundle['continuation']['record'] == previous['id']
                and bundle['continuation']['snapshot']['label'] == original['label']
                and bundle['snapshot']['label'] == resume_sample()['label'],
                '续跑档案未同时导出新旧两份输入')
    require(heals['id'] != drops['id'] and heals['id']
            == client.request('continuations',
                              dict(snapshot=successor, previous=previous['id'],
                                   decisions={'2': 'retry'}))['id'],
            '续跑档案标识不稳定')
    client.request('continuations',
                   dict(snapshot=successor, previous=previous['id'], decisions={'1': 'drop'}), 400)
    client.request('continuations',
                   dict(snapshot=key, previous=previous['id']), 400)
    return dict(previous=previous['result']['status'],
                inherited=inherited['inherited'], rejected=inherited['rejected'],
                dropped=drops['result']['status'], dropped_drained=drops['result']['drained'],
                retried=heals['result']['waves'][1]['status'])


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'switch', 'web') if kind == 'all' else (kind,)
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
