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
    if kind == 'merge':
        report = plan(first, second)
        require(report['result']['status'] == 'completed', '父版既定波次应可完成')
        left_data, right_data = deepcopy(original), deepcopy(original)
        # 更正甲：beacon-1 改到 tern-reed，sounder-0 加标签，beacon 回暖改为 3 分钟。
        for pod in left_data['pods']:
            if pod['name'] == 'beacon-1':
                pod['node'] = 'tern-reed'
            if pod['name'] == 'sounder-0':
                pod['labels']['note'] = 'a-side'
        # 更正乙：删除 tern-reed（其 Pod 迁往 heron-shale），放宽卷区，sounder-0 提额，回暖改为 2 分钟。
        right_data['nodes'] = [node for node in right_data['nodes'] if node['name'] != 'tern-reed']
        for pod in right_data['pods']:
            if pod['name'] in ('sounder-1', 'relay-0'):
                pod['node'] = 'heron-shale'
            if pod['name'] == 'sounder-0':
                pod['request']['cpu'] = 500
        right_data['volumes'][0]['zones'] = ['河东', '河西']
        for data, warmup in ((left_data, 3), (right_data, 2)):
            next(w for w in data['workloads'] if w['name'] == 'beacon')['warmup'] = warmup
        left_id = client.request('snapshots', left_data)['id']
        right_id = client.request('snapshots', right_data)['id']
        preview = client.request('merges/preview', dict(base=key, left=left_id, right=right_id))
        require(client.request('merges')['ids'] == [], '预览不应写入合并档案')
        conflicts = {c['id']: c for c in preview['conflicts']}
        semantic, warmup = 'ref:pods:estuary/beacon-1:node:tern-reed', 'workloads:estuary/beacon:warmup'
        require(set(conflicts) == {semantic, warmup}, '冲突识别不完整')
        require(preview['merged']['valid'], '自动合并候选应合法')
        kept = {(c['kind'], c['key'], c['field'], c['side']) for c in preview['auto']}
        require(('pods', 'estuary/sounder-0', 'labels', 'left') in kept
                and ('pods', 'estuary/sounder-0', 'request', 'right') in kept, '同对象不同字段应同时保留')
        require(not any(c['key'] == 'estuary/beacon-1' or c['key'] == 'tern-reed' for c in preview['auto']),
                '相互纠缠的改动不应自动合并')
        row = next(p for p in preview['plans'] if p['id'] == report['id'])
        require(row['outcomes']['base']['status'] == 'completed'
                and row['outcomes']['left']['status'] == 'completed'
                and row['outcomes']['right']['status'] == 'blocked'
                and row['outcomes']['merged']['status'] == 'completed', '既有计划在各方上的波次影响不正确')
        impact = conflicts[semantic]['impact']
        require(impact['left']['valid'] and impact['right']['valid'], '语义冲突两边都应可行')
        require(impact['left']['plans'][row['id']]['status'] == 'completed', '采用更正甲应保住既定波次')
        wave2 = impact['right']['plans'][row['id']]['waves'][1]
        require(wave2['status'] == 'blocked' and wave2['blocker'] == 'no_placement',
                '采用更正乙应预见到后续波失去兼容落点')
        client.request('merges', dict(base=key, left=left_id, right=right_id, resolutions={}), 400)
        client.request('merges', dict(base=key, left=left_id, right=right_id,
                                      resolutions={semantic: 'left', warmup: 'middle'}), 400)
        chosen = {semantic: 'left', warmup: 'left'}
        merged = client.request('merges', dict(base=key, left=left_id, right=right_id, resolutions=chosen))
        again = client.request('merges', dict(base=key, left=left_id, right=right_id, resolutions=chosen))
        require(again['id'] == merged['id'] and again['snapshot'] == merged['snapshot'], '重复确认改写了合并档案')
        require(client.request('merges')['ids'] == [merged['id']], '重复确认应只保留一份档案')
        archive = client.request(f"merges/{merged['id']}")
        require(archive['inputs']['base'] == key and archive['inputs']['resolutions'] == chosen,
                '合并档案未记录父版与取舍')
        final = client.request(f"snapshots/{merged['snapshot']}")
        pods = {pod['name']: pod for pod in final['pods']}
        require(pods['beacon-1']['node'] == 'tern-reed'
                and 'tern-reed' in {node['name'] for node in final['nodes']}, '语义取舍未生效')
        require(pods['sounder-0']['labels'].get('note') == 'a-side'
                and pods['sounder-0']['request']['cpu'] == 500, '同对象两处更正应同时保留')
        require(final['volumes'][0]['zones'] == ['河东', '河西'], '卷许可调整应保留')
        require(next(w for w in final['workloads'] if w['name'] == 'beacon')['warmup'] == 3, '字段取舍未生效')
        for snapshot_id in (key, left_id, right_id):
            client.request(f'snapshots/{snapshot_id}')
        rerun = client.request('rehearsals', dict(snapshot=merged['snapshot'], waves=[first, second], pressure={}))
        require(rerun['result']['status'] == 'completed', '合并结果应能完成既定波次')
        return {'id': merged['id'], 'snapshot': merged['snapshot'], 'conflicts': sorted(conflicts)}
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
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('merge', 'snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web') if kind == 'all' else (kind,)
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
