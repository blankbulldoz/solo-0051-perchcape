"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import json
from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import scenario, snapshot as snapshot_mod, uncertainty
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
    if kind == 'uncertainty':
        # 保证安全：rail-mist 已停调度且只承载固定 Pod，其可能离线不改变任何落位与预算。
        safe = client.request('rehearsals', dict(
            snapshot=key, waves=[first],
            uncertainty=dict(faults=[dict(name='dead-rail',
                                          effects=[dict(kind='node_offline', target='rail-mist')])])))['result']
        require(safe['verdict'] == 'guaranteed_safe' and safe['enumeration']['exact']
                and safe['enumeration']['feasible_worlds']['lower'] == 2, '保证安全情形判定错误')
        # 所有情形受阻：确定压力已把 beacon-0 仅有的两个合格落点余量挤空（无故障世界即
        # no_placement），叠加一个只动预算的不确定观察后，每个情形仍受阻。
        squeeze = dict(reserves={'gull-sand': {'cpu': 1900}, 'heron-shale': {'cpu': 2500}})
        blocked = client.request('rehearsals', dict(
            snapshot=key, waves=[first], pressure=squeeze,
            uncertainty=dict(faults=[dict(name='relay-jitter',
                                          effects=[dict(kind='pod_unready', target='estuary/relay-0')])])))['result']
        require(blocked['verdict'] == 'all_blocked', '所有情形受阻判定错误')
        require(all(w['summary']['status'] == 'blocked' for w in blocked['worlds']), '存在未阻断的情形却判全阻')
        require(blocked['blocker_codes'].get('no_placement') and blocked['blocker_codes'].get('budget'),
                '未区分移走落点与预算两类阻断原因')
        # 证据仍不足：单一故障时基线可撤、故障情形被预算阻断。
        mixed = client.request('rehearsals', dict(
            snapshot=key, waves=[first],
            uncertainty=dict(faults=[dict(name='rack-b',
                                          effects=[dict(kind='node_offline', target='heron-shale')])])))['result']
        require(mixed['verdict'] == 'inconclusive'
                and mixed['enumeration']['feasible_worlds'] == {'lower': 1, 'upper': 1},
                '证据不足判定或可行情形计数错误')
        # 关联反例：同一物理故障同时带来节点离线（移走落点）和 Pod 失就绪（只动预算）。
        correlated = dict(faults=[dict(name='gull-sand-down', effects=[
            dict(kind='node_offline', target='gull-sand'),
            dict(kind='pod_unready', target='estuary/beacon-1')])])
        corr = client.request('rehearsals', dict(snapshot=key, waves=[first],
                                                  uncertainty=correlated))['result']
        require(corr['enumeration']['total_worlds'] == 2, '关联故障未按同起同落折叠情形')
        independent_worlds = uncertainty.independent_worlds(corr['faults'])
        impossible = uncertainty.impossible_worlds(corr['faults'])
        require(independent_worlds == 4 and len(impossible) == 2,
                '独立枚举反例的不可能情形数量不符')
        # 直接复算独立假设造出的不可能服务状态，作为可核对反例落档。
        base_snapshot = snapshot_mod.read(original)
        base_stress = scenario.pressure({}, base_snapshot)
        counter = uncertainty.correlation_counterexample(
            base_snapshot, [first], base_stress,
            uncertainty.read(correlated, base_snapshot, base_stress))
        require(counter['independent_world_count'] == 4
                and len(counter['correlated_worlds']) == 2
                and counter['impossible_worlds'][0]['observed']['pod_ready'] is False,
                '关联反例未复现节点在线而副本失就绪的不可能状态')
        # 只影响预算的效应（pod_unready）与移走落点的效应（node_offline）都在覆盖清单里。
        require(set(corr['coverage']['effect_kinds']) == {'node_offline', 'pod_unready'},
                '覆盖条件缺少效应类别')
        # 大关联场景只给上下界：7 个故障共 128 情形，默认上限 64。
        large = dict(faults=[
            dict(name='f0', effects=[dict(kind='node_offline', target='rail-mist')]),
            dict(name='f1', effects=[dict(kind='node_offline', target='tern-reed')]),
            dict(name='f2', effects=[dict(kind='node_offline', target='tern-flint')]),
            dict(name='f3', effects=[dict(kind='pod_unready', target='estuary/beacon-0')]),
            dict(name='f4', effects=[dict(kind='pod_unready', target='estuary/beacon-2')]),
            dict(name='f5', effects=[dict(kind='pod_unready', target='estuary/sounder-0')]),
            dict(name='f6', effects=[dict(kind='pod_unready', target='estuary/relay-0')])])
        bounded = client.request('rehearsals', dict(snapshot=key, waves=[first],
                                                     uncertainty=large))['result']
        require(not bounded['enumeration']['exact'] and bounded['verdict'] == 'inconclusive'
                and bounded['enumeration']['total_worlds'] == 128
                and bounded['enumeration']['sampled_worlds'] == 9
                and bounded['enumeration']['feasible_worlds']['upper']
                > bounded['enumeration']['feasible_worlds']['lower'],
                '大场景未按上下界输出')
        # 已被确定压力条件锁定的节点不能再当不确定观察。
        client.request('rehearsals', dict(
            snapshot=key, waves=[first], pressure=dict(offline=['gull-sand']),
            uncertainty=dict(faults=[dict(name='x',
                                          effects=[dict(kind='node_offline', target='gull-sand')])])), 400)
        return dict(safe=safe['verdict'], blocked=blocked['verdict'], mixed=mixed['verdict'],
                    correlated_worlds=corr['enumeration']['total_worlds'],
                    independent_worlds=independent_worlds,
                    impossible_states=[item['partial_effects'] for item in impossible],
                    counterexample=counter['impossible_worlds'],
                    bounds=bounded['enumeration']['feasible_worlds'],
                    evidence_gap=bounded['evidence_gap'][:24])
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
             'wave-run', 'plan', 'risk', 'uncertainty', 'archive', 'web') if kind == 'all' else (kind,)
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
