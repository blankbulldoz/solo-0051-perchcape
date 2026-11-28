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
from .emergency import EmergencyArchive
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
    if kind in ('failover-far', 'failover-reflow'):
        raw = json.loads((Path(__file__).resolve().parents[1] / 'examples' / 'failover.json').read_bytes())
        snapshot = client.request('snapshots', raw)
        key = snapshot['id']
        policy = {
            'source_zone': '东区',
            'zone_latency': [
                {'zone': '西区', 'latency': 18},
                {'zone': '远区', 'latency': 70},
            ],
            'workloads': [
                {'namespace': 'tide', 'name': 'lighthouse', 'priority': 10, 'latency_budget': 25},
                {'namespace': 'tide', 'name': 'tidalstream', 'priority': 20, 'latency_budget': 40},
                {'namespace': 'tide', 'name': 'harbormap', 'priority': 50, 'latency_budget': 50},
                {'namespace': 'tide', 'name': 'driftlog', 'priority': 80, 'latency_budget': 60},
            ],
            'movable_volumes': [
                {'namespace': 'tide', 'name': 'beacon-ledger', 'zones': ['西区', '远区'],
                 'detach_minutes': 2, 'attach_minutes': 3},
                {'namespace': 'tide', 'name': 'drift-archive', 'zones': ['西区'],
                 'detach_minutes': 1, 'attach_minutes': 2},
            ],
            'reflow_batch': 1,
            'assume_recovered': kind == 'failover-reflow',
        }
        report = client.request('emergencies', dict(snapshot=key, policy=policy))
        result = report['result']
        rescued = [move['pod'] for move in result['cutover']['moves']]
        stranded = [(row['pod'], row['reason']['code']) for row in result['cutover']['abandoned']]
        # 高优先级服务先保住：灯塔与潮列全部落西区，且实测延迟在各自预算内。
        require(all(move['to_zone'] == '西区' and move['latency'] <= move['latency_budget']
                    for move in result['cutover']['moves']), '切区落点违反延迟预算')
        blocked = {code for row in result['cutover']['abandoned'] for code in row.get('reason_codes', [row['reason']['code']])}
        require('latency_budget' in blocked, '缺少延迟预算阻断证据')
        require('volume_zone' in blocked, '缺少可迁卷阻断证据')
        require('daemon_pod' in blocked or 'pinned_pod' in blocked, '非托管副本未被排除')
        # 远区有容量但不可接受：driftlog 在远区同时撞延迟与卷两堵墙，西区又无余量。
        far_rows = [cand for row in result['cutover']['abandoned']
                    for cand in row.get('candidates', []) if cand['zone'] == '远区']
        if far_rows:
            far_codes = {reason['code'] for cand in far_rows for reason in cand['reasons']}
            require({'latency_budget', 'volume_zone'} <= far_codes, '远区壁垒未同时记录延迟与卷原因')
        # 共享 beacon-ledger 的两个工作负载延迟预算不同，须分别留痕。
        budgets = {move['pod']: move['latency_budget'] for move in result['cutover']['moves']}
        require(budgets.get('tide/lighthouse-0') == 25 and budgets.get('tide/harbormap-0') == 50,
                '同卷不同延迟预算未分别生效')
        if kind == 'failover-far':
            require(result['status'] == 'degraded', '存在未救回项时应为降级状态')
            require(result['reflow']['reason']['code'] == 'source_zone_still_lost', '故障区未恢复不应给出回迁')
            require(result['reflow']['closure']['earliest_minute'] is None, '未回迁时不得声明可结束应急')
            return dict(status=result['status'], rescued=rescued, stranded=stranded,
                        reflow=result['reflow']['reason'])
        # 分阶段回迁：逐批推进，剩余服务在每批之间保持就绪。
        require(result['status'] == 'reflowed' and result['reflow']['feasible'], '回迁未能完成')
        stages = result['reflow']['stages']
        require(len(stages) == len(rescued) and all(stage['moves'] for stage in stages),
                '回迁未按单副本分阶段')
        require(all(budget['allowed'] for stage in stages for budget in stage['budgets']),
                '回迁过程存在未被拦截的预算击穿')
        require(all(move['to_node'].startswith('cove-east') for stage in stages for move in stage['moves']),
                '回迁目标不在原区')
        closure = result['reflow']['closure']
        require(closure['earliest_minute'] is not None and not closure['still_exiled']
                and not closure['warming'], '应急结束条件计算错误')
        replay = client.request(f'emergencies/{report["id"]}/replay')
        require(replay['matches'], '应急档案复算不一致')
        bundle = client.request(f'emergencies/{report["id"]}/bundle')
        require(bundle['snapshot']['label'] == raw['label'], '证据包未绑定原快照')
        return dict(status=result['status'], rescued=rescued, stranded=stranded,
                    stages=[len(stage['moves']) for stage in stages],
                    earliest_closure_minute=closure['earliest_minute'])
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web',
             'failover-far', 'failover-reflow') if kind == 'all' else (kind,)
    with TemporaryDirectory(prefix='perchcape-') as directory:
        store = Store(directory)
        with server('127.0.0.1', 0, API(Archive(store), EmergencyArchive(store))) as app:
            worker = Thread(target=app.serve_forever)
            worker.start()
            try:
                client = QuickClient(app.server_port)
                for name in names:
                    print(json.dumps({'workflow': name, 'result': explore(client, name)}, ensure_ascii=False))
            finally:
                app.shutdown()
                worker.join()
