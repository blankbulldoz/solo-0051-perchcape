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


def _sample_variant(original, pods):
    variant = deepcopy(original)
    index = {p['name']: p for p in variant['pods']}
    for name, changes in pods.items():
        index[name].update(changes)
    return variant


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
    if kind == 'reconcile':
        def freeze_variant(pods):
            return client.request('snapshots', _sample_variant(original, pods))['id']

        rehearsal = plan(first, second)
        rid = rehearsal['id']

        # 案例一：同名替换。交班时只拿到 t=9 的晚采样，随后补交 t=1 中间采样。
        late = freeze_variant({
            'beacon-0': {'node': 'heron-shale', 'uid': 'pod-beacon-0-actual', 'ready': True},
            'beacon-1': {'node': 'heron-shale', 'uid': 'pod-beacon-1-actual', 'ready': True},
            'sounder-0': {'node': 'heron-shale', 'uid': 'pod-sounder-0-actual', 'ready': True},
        })
        v1 = client.request('reconciliations', {
            'rehearsal': rid, 'anchor': '2026-11-20T02:00:00+00:00',
            'observations': [{'snapshot': late, 'timestamp': '2026-11-20T02:09:00+00:00',
                              'note': '交班后普查'}]})
        v1_kinds = {bucket: [e['kind'] for e in v1[bucket]]
                    for bucket in ('confirmed', 'deviations', 'possible', 'missing_evidence')}
        require(v1['status'] == 'deviation_found' and v1['version'] == 1, '同名替换案 v1 状态错误')
        require(v1_kinds['possible'].count('move_possible') == 3, '缺少中间过程时迁移只能判可能')
        require(v1_kinds['deviations'].count('same_name_replaced') == 3, '同名替换未记为偏离')
        require(all(e == 'budget_unprovable' or e == 'observation_gap' for e in v1_kinds['missing_evidence']),
                '空档与预算不可证明分类错误')

        middle = freeze_variant({
            'beacon-0': {'node': 'heron-shale', 'ready': False},
            'sounder-0': {'node': 'heron-shale', 'ready': False},
        })
        v2 = client.request('reconciliations/append', {
            'rehearsal': rid, 'predecessor': v1['id'],
            'observations': [{'snapshot': middle, 'timestamp': '2026-11-20T02:01:00+00:00',
                              'note': '补交的中间采样'}]})
        v2_kinds = {bucket: [e['kind'] for e in v2[bucket]]
                    for bucket in ('confirmed', 'deviations', 'possible', 'missing_evidence')}
        require(v2['case'] == v1['case'] and v2['version'] == 2 and v2['predecessor'] == v1['id'],
                '补交未形成同案例版本链')
        require(v2_kinds['confirmed'].count('move_confirmed') == 2, '补交后波 1 迁移仍无法确认')
        require(v2_kinds['possible'].count('move_possible') == 1, '波 2 迁移在空档下仍只能判可能')
        require(v2_kinds['deviations'].count('same_name_replaced') == 3, '替换偏离应继续保留')
        repeat = client.request('reconciliations/append', {
            'rehearsal': rid, 'predecessor': v1['id'],
            'observations': [{'snapshot': middle, 'timestamp': '2026-11-20T02:01:00+00:00',
                              'note': '补交的中间采样'}]})
        require(repeat['id'] == v2['id'], '相同补交应返回同一对账档案')
        conflicting = freeze_variant({'beacon-0': {'node': 'heron-shale', 'ready': True}})
        error = client.request('reconciliations/append', {
            'rehearsal': rid, 'predecessor': v2['id'],
            'observations': [{'snapshot': conflicting, 'minute': 1}]}, 400)['error']
        require('不能覆盖' in error, '同分钟冲突采样未被拒绝')
        frozen_v1 = client.request(f'reconciliations/{v1["id"]}')
        require(frozen_v1['counts'] == v1['counts'], '先前交接版本被补交覆盖')

        # 案例二：记录空档。只有维护后一份采样，所有迁移都无法被证据确认。
        gap_case = client.request('reconciliations', {
            'rehearsal': rid,
            'observations': [{'snapshot': late, 'minute': 9, 'note': '唯一的维护后普查'}]})
        gap_kinds = {bucket: [e['kind'] for e in gap_case[bucket]]
                     for bucket in ('confirmed', 'deviations', 'possible', 'missing_evidence')}
        require(gap_case['case'] != v1['case'] and gap_case['version'] == 1, '两案未分开建档')
        require(gap_kinds['confirmed'] == ['retained_confirmed'], '空档案不应确认任何迁移')
        require(gap_kinds['possible'].count('move_possible') == 3, '空档案迁移应全部判可能')
        require(gap_kinds['missing_evidence'].count('budget_unprovable') == 3,
                '最终就绪不能证明预算从未被踩穿')
        risky_gaps = [g for g in gap_case['gaps'] if g['risk_window']]
        require(risky_gaps and risky_gaps[0]['from_minute'] == 0, '风险窗口空档未标注')
        bundle = client.request(f'reconciliations/{gap_case["id"]}/bundle')
        require(set(bundle['snapshots']) == {late, gap_case['baseline_snapshot']}
                and bundle['evidence']['id'] == gap_case['id'], '对账包缺少可追溯采样')
        index = client.request('reconciliations')
        require(len(index['cases']) == 2, '档案索引未按案例归并版本')
        return {'replacement_case': {'v1': v1['counts'], 'v2': v2['counts']},
                'gap_case': gap_case['counts'], 'cases': len(index['cases'])}
    if kind == 'web':
        html = client.request('/', api=False)
        client.request('/app.js', api=False)
        client.request('/style.css', api=False)
        record = plan(first)
        found = client.request('rehearsals')['ids']
        require('节点撤离预演' in html and record['id'] in found, '交接入口无法发现预演')
        require('维护后对账' in html, '对账区块未出现在值班台')
        late_snapshot = client.request('snapshots', _sample_variant(original, {
            'beacon-0': {'node': 'heron-shale', 'uid': 'pod-beacon-0-web', 'ready': True}}))['id']
        report = client.request('reconciliations', {'rehearsal': record['id'],
            'observations': [{'snapshot': late_snapshot, 'minute': 6, 'note': '值班台对账'}]})
        cases = client.request('reconciliations')['cases']
        require(report['case'] and any(group['case'] == report['case'] for group in cases),
                '对账案例未进入索引')
        return {'page': '节点撤离预演', 'evidence': found, 'reconciliation': report['status']}
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'reconcile', 'web') if kind == 'all' else (kind,)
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
