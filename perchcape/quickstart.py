"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .api import API, PREFIX
from .archive import Archive
from .http import server
from .store import Store

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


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
    if kind == 'shrink':
        raw = json.loads((EXAMPLES / 'ebb.json').read_bytes())
        snap = client.request('snapshots', raw)
        key = snap['id']
        wave = dict(nodes=['reef-a'], wait=0)

        def approve(steps, boundary=None):
            body = dict(snapshot=key, steps=steps, boundary=boundary or {})
            return client.request('scale-plans', body)

        def run(plan_id):
            return client.request('rehearsals',
                                  dict(snapshot=key, waves=[wave], pressure={}, scale_plan=plan_id))

        # 1) 边界申报：成员白名单与分区白名单都拒绝越界缩容。
        client.request('scale-plans',
                       dict(snapshot=key,
                            steps=[dict(namespace='tide', workload='kraken', pod='tide/kraken-b', lag=3)],
                            boundary=dict(members=['tide/limpet-b'])), 400)
        client.request('scale-plans',
                       dict(snapshot=key,
                            steps=[dict(namespace='tide', workload='limpet', pod='tide/limpet-c', lag=3)],
                            boundary=dict(zones=['湾北'])), 400)

        # 2) 差顺序：先缩 reef-b 上的 kraken-b，但 lag=3，第一波 wait=0 时真实副本仍在。
        bad = approve([dict(namespace='tide', workload='kraken', pod='tide/kraken-b', lag=3)])
        bad_step = bad['preview']['steps'][0]
        require(bad_step['desired_after'] == 1 and bad_step['ready'] == ['tide/kraken-a', 'tide/kraken-b']
                and bad_step['zones']['湾北']['retiring'] == 1,
                '缩容预演未同时保留期望数、真实就绪数与分区待退情况')
        bad_run = run(bad['id'])['result']
        blocker = bad_run['waves'][0]['blocker']
        require(bad_run['status'] == 'blocked' and blocker['code'] == 'no_placement'
                and blocker['pod'] == 'tide/kraken-a'
                and bad_run['waves'][0]['retiring'] == ['tide/kraken-b'],
                '期望数已降但真实副本未消失时，reef-b 不应腾出容量')
        # 百分比预算的分母已按新期望数重算。
        floor = next(row for row in bad_run['waves'][0]['budgets'] if row['budget'] == 'tide/kraken-floor')
        require(floor['desired'] == 1 and floor['minimum'] == 1 and floor['allowed'],
                '缩容后百分比预算分母未随期望数立即变化')

        # 3) 相反顺序：先缩 reef-b 上的 limpet-b（lag=0），reef-b 在窗口开始前空出一槽。
        good = approve([dict(namespace='tide', workload='limpet', pod='tide/limpet-b', lag=0)])
        good_run = run(good['id'])['result']
        require(good_run['status'] == 'completed',
                f'按相反顺序应当走完整波，实际 {good_run["waves"][0]["blocker"]}')
        move = good_run['waves'][0]['moves'][0]
        require(move['pod'] == 'tide/kraken-a' and move['to_node'] == 'reef-b',
                '腾出的 reef-b 槽位应承接 reef-a 的替身')
        require(good_run['waves'][0]['vanished'] == ['tide/limpet-b']
                and good_run['scale_events'][0]['vanish_at'] == 0,
                '证据未保留真实副本消失与缩容登记事件')

        # 4) 审批证据可复算，且缩容档案随证据包导出。
        good_record = run(good['id'])
        replay = client.request(f'rehearsals/{good_record["id"]}/replay')
        require(replay['matches'], '带缩容方案的预演复算不一致')
        bundle = client.request(f'rehearsals/{good_record["id"]}/bundle')
        require(bundle['scale_plan']['id'] == good['id'], '证据包缺少缩容审批档案')
        client.request('rehearsals',
                       dict(snapshot=key, waves=[wave], pressure={}, scale_plan='f' * 64), 404)
        other_raw = deepcopy(raw)
        other_raw['label'] = raw['label'] + ' · 另一份采集'
        other = client.request('snapshots', other_raw)
        cross = client.request('rehearsals',
                               dict(snapshot=other['id'], waves=[wave], pressure={},
                                    scale_plan=good['id']), 409)
        require('快照' in cross['error'], '跨快照引用缩容方案的冲突理由不明确')
        listed = client.request('scale-plans')['ids']
        require(good['id'] in listed and bad['id'] in listed, '缩容审批档案未进入列表')
        return dict(boundary='拒绝越界成员与分区', blocked=blocker['code'],
                    bad_desired=floor['desired'], good_move=move)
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
             'wave-run', 'plan', 'risk', 'shrink', 'archive', 'web') if kind == 'all' else (kind,)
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
