"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
import threading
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
    if kind == 'approvals':
        return explore_approvals(client, key)
    raise RuntimeError(f'未知示例 {kind}')


def explore_approvals(client, key):
    """多团队替代维护安排的合并审批与撤销重评。"""
    def submit(team, waves, pressure=None, title=None):
        payload = dict(team=team, title=title or team, snapshot=key, waves=waves,
                       pressure=pressure or {})
        return client.request('proposals', payload)

    def post(route, pid, status=200):
        return client.request(route, dict(proposal=pid), status)

    def view(pid):
        return next(row for row in client.request('proposals')['proposals']
                    if row['proposal'] == pid)

    # 两份候选单独都可执行；team-b 的等待让替身先回暖。
    alpha = submit('team-a', [dict(nodes=['gull-ink'], wait=0)])
    beta = submit('team-b', [dict(nodes=['gull-sand'], wait=4)])
    preview = client.request('proposals/preview', dict(proposal=beta['proposal']))
    require(preview['standalone']['result']['status'] == 'completed', '候选单独预演应可执行')
    require(preview['merged']['result']['status'] == 'completed' and preview['confirmable'],
            '互不影响的波次应能共存')

    # 同一团队重新提交：旧候选留作证据，状态变为 superseded。
    alpha_v2 = submit('team-a', [dict(nodes=['gull-ink'], wait=1)], title='team-a-v2')
    old = view(alpha['proposal'])
    require(old['status'] == 'superseded' and old['supersede'] == alpha_v2['proposal'],
            '旧候选未作为被取代证据保留')

    # 两个请求同时确认同一节点：恰有一个成功，另一个的冲突与合并预演一致。
    rival_a = submit('team-d', [dict(nodes=['heron-shale'], wait=0)])
    rival_b = submit('team-e', [dict(nodes=['heron-shale'], wait=0)])
    outcomes = {}
    barrier = threading.Barrier(2)

    def race(ident, pid):
        barrier.wait()
        try:
            post('proposals/confirm', pid)
            outcomes[ident] = 'confirmed'
        except RuntimeError:
            outcomes[ident] = 'conflict'

    threads = [Thread(target=race, args=('d', rival_a['proposal'])),
               Thread(target=race, args=('e', rival_b['proposal']))]
    for worker in threads:
        worker.start()
    for worker in threads:
        worker.join()
    require(sorted(outcomes.values()) == ['confirmed', 'conflict'], '并行确认必须恰好一成一拒')
    winner = rival_a['proposal'] if outcomes['d'] == 'confirmed' else rival_b['proposal']
    loser = rival_b['proposal'] if winner == rival_a['proposal'] else rival_a['proposal']
    loser_preview = client.request('proposals/preview', dict(proposal=loser))
    require(not loser_preview['confirmable']
            and {row['code'] for row in loser_preview['conflicts']} == {'maintenance_overlap'},
            '审批结果与合并预演不一致')

    # 撤销胜出安排后，落选候选按新共享时刻表立即重评为可确认。
    post('proposals/revoke', winner)
    require(view(loser)['confirmable'] and not view(loser)['conflicts'], '撤销后未重新评估候选')

    # 第三份候选与 team-b 承诺同一节点，构成同一时段容量占用冲突。
    gamma = submit('team-c', [dict(nodes=['gull-sand'], wait=4)])
    post('proposals/confirm', alpha_v2['proposal'])
    post('proposals/confirm', beta['proposal'])
    blocked = post('proposals/confirm', gamma['proposal'], 409)
    codes = {row['code'] for row in blocked['conflicts']}
    require('maintenance_overlap' in codes and '维护目标重叠' in blocked['error'],
            '审批冲突不可读或未识别同一时段承诺')
    gamma_view = view(gamma['proposal'])
    require(gamma_view['status'] == 'pending' and not gamma_view['confirmable'],
            '被阻断的候选不应改变原状态')

    # 撤销已确认安排后，待决候选按新共享时刻表立即重评并可确认。
    shared_before = client.request('schedule')
    require(set(shared_before['proposals']) == {alpha_v2['proposal'], beta['proposal']},
            '共享时刻表应只含已确认安排')
    post('proposals/revoke', beta['proposal'])
    gamma_after = view(gamma['proposal'])
    require(gamma_after['confirmable'] and not gamma_after['conflicts'], '撤销后未重新评估候选')
    post('proposals/confirm', gamma['proposal'])
    shared = client.request('schedule')
    waves = [(row['team'], row['nodes'], row['status']) for row in shared['merged']['result']['waves']]
    require(all(row[2] == 'completed' for row in waves) and not shared['conflicts'],
            '并行且互不影响的波次未能共存')
    return dict(conflict=sorted(codes), race=outcomes, waves=waves,
                schedule=shared['proposals'])


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web', 'approvals') if kind == 'all' else (kind,)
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
