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
        walk = client.request(f'rehearsals/{identity}/steps')
        require(walk['matches'] and [step['facts']['status'] for step in walk['steps']] == ['completed', 'completed']
                and all(step['trial']['committed'] for step in walk['steps']), '成功档案的逐步视图不完整')
        return {'id': identity, 'matches': replay['matches'], 'steps': len(walk['steps'])}
    if kind == 'steps':
        stress = {'reserves': {'gull-sand': {'cpu': 1900}, 'heron-shale': {'cpu': 1900}}}
        success = plan(first, second)
        failing = plan(dict(nodes=['gull-sand'], wait=0), dict(nodes=['tern-reed'], wait=4), stress=stress)
        archived = client.request(f'rehearsals/{failing["id"]}/steps')
        require(archived['matches'] and archived['result'] == failing['result'],
                '失败档案的逐步重放与历史结果不同')
        draft = client.request('steps', dict(snapshot=key, waves=failing['inputs']['waves'], pressure=stress))
        second = draft['steps'][1]
        trial = second['trial']
        require(second['facts']['status'] == 'blocked' and second['facts']['blocker']['code'] == 'no_placement',
                '放置中途失败未进入逐步诊断')
        require(trial['recovered'] and trial['stage'] == 'placement' and trial['proposed']
                and not trial['committed'], '回暖后的中途失败诊断缺少中间状态或未提交动作')
        require(second['next']['minute'] == 4 and [r['node'] for r in second['next']['replicas']]
                == [r['node'] for r in second['start']['replicas']]
                and second['facts']['moves'] == [], '失败波次留下半波落位或丢失了等待')
        start = second['next']
        held = client.request('steps', dict(snapshot=key, pressure=stress, start=start,
                                            waves=[dict(nodes=['heron-shale'], wait=0)]))
        other = client.request('steps', dict(snapshot=key, pressure=stress, start=start,
                                             waves=[dict(nodes=['tern-reed'], wait=2)]))
        again = client.request('steps', dict(snapshot=key, pressure=stress, start=start,
                                             waves=[dict(nodes=['heron-shale'], wait=0)]))
        require(held['result'] == again['result'] and held['result']['status'] == 'completed'
                and other['result']['waves'][0]['status'] == 'blocked' and other['steps'][0]['start'] == start,
                '同一先前状态的后续方案互相污染')
        fresh = client.request('steps', dict(snapshot=key, pressure=stress,
                                             waves=[dict(nodes=['gull-sand'], wait=0), dict(nodes=['tern-reed'], wait=4)]))
        require(fresh['result'] == failing['result'], '逐步试算与整案预演结果不同')
        success_walk = client.request(f'rehearsals/{success["id"]}/steps')
        require(success_walk['matches'] and [{'index': step['index']} | step['facts'] for step in success_walk['steps']]
                == success['result']['waves'] and all(step['trial']['committed'] for step in success_walk['steps']),
                '成功档案的逐步视图与整案预演不一致')
        client.request('steps', dict(snapshot=key, pressure=stress, start=start | {'snapshot': 'a' * 64},
                                     waves=[dict(nodes=['heron-shale'], wait=0)]), 400)
        return dict(blocker=second['facts']['blocker']['code'], recovered=trial['recovered'],
                    proposed=trial['proposed'], held=held['result']['waves'][0]['status'])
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
             'wave-run', 'plan', 'risk', 'archive', 'steps', 'web') if kind == 'all' else (kind,)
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
