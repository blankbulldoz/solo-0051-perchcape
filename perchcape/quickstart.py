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


class QuickClient:
    def __init__(self, port, store):
        self.url = f'http://127.0.0.1:{port}'
        self.store = store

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
    if kind == 'contrast':
        from . import rehearsal, scenario, snapshot
        from .canonical import fingerprint
        from .rules import get

        updated = deepcopy(original)
        for budget in updated['budgets']:
            if budget['name'] == 'core-floor':
                budget['max_unavailable'] = 3
        newer = client.request('snapshots', updated)['id']
        archived_snapshot = snapshot.read(original)
        waves = scenario.read({'waves': [dict(nodes=['tern-reed'], wait=0),
                                         dict(nodes=['gull-sand'], wait=0)]}, archived_snapshot)
        stress = scenario.pressure({}, archived_snapshot)
        archived = rehearsal.simulate(archived_snapshot, waves, stress, get('perchcape-1'))
        payload = dict(inputs=dict(snapshot=archived_snapshot.id, waves=waves, pressure=stress,
                                   ruleset='perchcape-1'), result=archived)
        identity = fingerprint(payload)
        client.store.put('rehearsals', identity, payload)

        view = client.request('contrasts', dict(record=identity, snapshot=newer))
        require(view['cells'][0]['result'] == archived and view['cells'][1]['available']
                and view['cells'][1]['result'] != archived, '当前规则对照未保留原结论')
        require(view['cells'][2]['available'] and view['cells'][3]['available'], '只换规则与只换输入的对照缺格')
        require(view['effects'][0]['difference'] is not None and view['effects'][1]['difference'] is not None,
                '规则与输入各自的作用未分开')
        rule_signal = view['dimensions']['rule']['first_difference']
        input_signal = view['dimensions']['input']['first_difference']
        require(rule_signal is not None and input_signal is not None and rule_signal['slot'] != input_signal['slot'],
                '规则与输入偏离未分别列出')
        require(view['dimensions']['rule']['first_change']['id'] == 'warmup.floor', '最早规则偏离归因错误')
        require(view['dimensions']['input']['first_fact']['field'] == 'max_unavailable', '输入偏离归因错误')

        legacy = json.loads((Path(__file__).resolve().parents[1] / 'examples' / 'legacy'
                             / 'retired-records.json').read_bytes())['records'][0]
        client.store.put('rehearsals', legacy['id'],
                         {name: value for name, value in legacy.items() if name != 'id'})
        retired = client.request('contrasts', dict(record=legacy['id'], snapshot=newer))
        by_id = {cell['id']: cell for cell in retired['cells']}
        require(by_id['original']['result'] == legacy['result'] and not by_id['original-on-new']['available'],
                '退役规则记录应保留原结论但缺控制格')
        proofs = {proof['id']: proof['provable'] for proof in retired['proofs']}
        require(proofs['recorded-conclusion'] and proofs['current-on-original']
                and proofs['current-on-new'] and proofs['input-attribution']
                and not proofs['original-replay'] and not proofs['rule-attribution'],
                '退役规则的可证结论边界不清')
        require(retired['earliest']['status'] == 'partial', '退役规则的偏离状态未标明不可隔离')
        client.request('contrasts', dict(record='c' * 64), status=404)
        client.request('contrasts', dict(record=identity, ruleset='perchcape-0'), status=400)
        markers = client.request('rulesets')['rulesets']
        require(any(item['id'] == 'perchcape-0' and not item['executable'] for item in markers),
                '规则版本清单未标明不可执行')
        return {'contrast': view['summary'], 'retired': retired['summary'],
                'proofs': [proof['id'] for proof in retired['proofs'] if proof['provable']]}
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
             'wave-run', 'plan', 'risk', 'archive', 'contrast', 'web') if kind == 'all' else (kind,)
    with TemporaryDirectory(prefix='perchcape-') as directory:
        store = Store(directory)
        with server('127.0.0.1', 0, API(Archive(store))) as app:
            worker = Thread(target=app.serve_forever)
            worker.start()
            try:
                client = QuickClient(app.server_port, store)
                for name in names:
                    print(json.dumps({'workflow': name, 'result': explore(client, name)}, ensure_ascii=False))
            finally:
                app.shutdown()
                worker.join()
