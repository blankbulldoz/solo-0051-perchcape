"""Run the bundled scenario through the production HTTP interface in a temp directory."""
import copy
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
    if kind == 'rescue':
        demo = client.request('rescue-example')
        headland = client.request('snapshots', demo['snapshot'])
        hkey = headland['id']
        catalog = demo['catalog_doc']
        waves = demo['waves']

        def rescue(catalog_doc, stress=None):
            payload = dict(snapshot=hkey, waves=waves, pressure=stress or {}, catalog_doc=catalog_doc)
            return client.request('rescue', payload)

        # 目录外的试算先确认确实被容量挡住，救援才有意义。
        blocked = client.request('rehearsals', dict(snapshot=hkey, waves=waves))['result']
        require(blocked['status'] == 'blocked'
                and blocked['waves'][0]['blocker']['code'] == 'no_placement', '岬角场景未被容量阻断')

        result = rescue(catalog)
        require(result['status'] == 'feasible' and result['verification']['status'] == 'completed',
                '最低可行报价未能走完原定波次')
        require(not result['deficit_quote']['feasible'] and result['deficit_quote']['sku'] == 'dune-standard',
                '缺口相加的申请未被识别为不可执行')
        require(result['recommendation']['cost'] == 720
                and result['recommendation']['cost'] > result['deficit_quote']['cost'],
                '低价但落不了区的缺口报价应与可行报价区分开')
        require(all(alt['price_delta'] > 0 for alt in result['alternatives']), '备选应呈现不同报价点的价差')
        cheapest = result['recommendation']['cost']

        capped = rescue(catalog | {'budget_cap': cheapest - 1})
        require(capped['status'] == 'over_quota' and capped['budget']['exceeded'] == 1
                and capped['verification']['status'] == 'completed', '预算封顶判定或差额错误')

        no_east = copy.deepcopy(catalog)
        no_east['catalog'] = [{**sku, 'zones': [zone for zone in sku['zones'] if zone != '河东']}
                              for sku in no_east['catalog']]
        structural = rescue(no_east)
        require(structural['status'] == 'catalog_infeasible' and 'catalog_infeasible' != capped['status']
                and any(row['zone'] == '河东' and row['missing'] for row in structural['diagnosis']['zones']),
                '未区分目录本身无法满足与超出报价上限')
        require(structural.get('budget') is None and 'recommendation' not in structural,
                '目录无法满足时不应给出报价申请')

        late = rescue(catalog | {'delivery_minute': 5})
        require(late['status'] == 'catalog_infeasible'
                and late['diagnosis']['code'] == 'delivery_too_late', '交付时刻约束未生效')

        # 把建议并入快照后通过生产 rehearsals 接口复算，验证“加入试算后走完原定波次”。
        widened = copy.deepcopy(headland)
        widened['nodes'] = widened['nodes'] + result['rescue_nodes']
        adopted = client.request('snapshots', widened)
        rerun = client.request('rehearsals', dict(snapshot=adopted['id'], waves=waves))['result']
        require(rerun['status'] == 'completed', '建议节点并入快照后未能复算通过')
        return dict(recommendation=result['recommendation'], deficit=result['deficit_quote']['sku'],
                    over_quota=capped['budget'], infeasible=structural['diagnosis']['zones'])
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web', 'rescue') if kind == 'all' else (kind,)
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
