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
    if kind == 'attachments':
        def volume_sample(attachments, extra_pods=(), extra_volumes=(), relocate=(),
                          zones=('河东',), prune=True):
            sample = deepcopy(original)
            sample['label'] = f'附件采样 · {len(attachments)}'
            if prune:
                kept = ('beacon-0', 'shore-watch', *extra_pods)
                sample['pods'] = [pod for pod in sample['pods'] if pod['name'] in kept]
            for name, node in relocate:
                holder = next(pod for pod in sample['pods'] if pod['name'] == name)
                holder['node'] = node
            for name in extra_volumes:
                holder = next(pod for pod in sample['pods'] if pod['name'] == name)
                if 'soundings' not in holder['volumes']:
                    holder['volumes'].append('soundings')
            sample['volumes'] = [dict(namespace='estuary', name='soundings',
                                      zones=list(zones), attachments=attachments)]
            return sample

        def verdict(view, node):
            row = next(item for item in view['candidates'] if item['node'] == node)
            return row, next(item for item in row['volumes']['verdicts']
                             if item['volume'] == 'soundings')

        # 多工作负载共用附件：另一个仍在使用的持有者把预计释放推到最晚持有者。
        shared = client.request('snapshots', volume_sample(
            [{'node': 'gull-sand', 'detach_at': 3,
              'holders': [{'pod': 'estuary/beacon-1', 'release_at': 5},
                          {'pod': 'estuary/shore-watch', 'release_at': 9}]}],
            extra_pods=('beacon-1',), extra_volumes=('shore-watch',),
            relocate=(('shore-watch', 'gull-sand'),)))['id']
        shared_view = client.request('inspect', dict(snapshot=shared, pod='estuary/beacon-0'))
        same_row, same_node = verdict(shared_view, 'gull-sand')
        waiting_row, waiting = verdict(shared_view, 'heron-shale')
        require(same_node['status'] == 'ready' and same_node['mode'] == 'same_node'
                and same_row['eligible'], '附件所在节点应允许同节点立即重挂')
        require(waiting['status'] == 'waiting' and waiting['available_at'] == 9
                and any(r['code'] == 'volume_attached' for r in waiting_row['reasons'])
                and not waiting_row['eligible'], '共用附件未按最晚持有者推迟释放')

        # 已终止副本留下的孤儿附件：无持有者，仅按解绑时刻判断；同节点替身可立即重挂。
        stale = client.request('snapshots', volume_sample(
            [{'node': 'gull-sand', 'detach_at': 6, 'holders': []}]))['id']
        stale_view = client.request('inspect', dict(snapshot=stale, pod='estuary/beacon-0'))
        _, orphan = verdict(stale_view, 'gull-ink')
        require(orphan['status'] == 'waiting' and orphan['available_at'] == 6,
                '孤儿附件应按预计解绑时刻等待')
        same_row, same_node = verdict(stale_view, 'gull-sand')
        require(same_node['status'] == 'ready' and same_node['mode'] == 'same_node',
                '同节点替身应可立即重新挂载附件')

        # 附件留在正在撤离的原节点：其他允许区节点都要等跨节点重挂，整波放置失败并撤销。
        bound = client.request('snapshots', volume_sample(
            [{'node': 'gull-ink', 'detach_at': 6, 'holders': []}],
            prune=False))['id']
        bound_view = client.request('inspect', dict(snapshot=bound, pod='estuary/beacon-0'))
        bound_row, bound_verdict = verdict(bound_view, 'heron-shale')
        require(bound_verdict['status'] == 'waiting' and not bound_row['eligible'],
                '原节点附件未释放时，允许区节点也应等待')
        blocked = client.request('rehearsals',
                                 dict(snapshot=bound, waves=[dict(nodes=['gull-ink'], wait=0)]))['result']
        require(blocked['status'] == 'blocked' and blocked['waves'][0]['blocker']['code'] == 'no_placement',
                '等待释放的附件应使整波试算阻断')
        # 检查与试算对同一时点（第 0 分钟）必须给出一致结论。
        rehearsal_row = next(item for item in blocked['waves'][0]['blocker']['candidates']
                             if item['node'] == 'heron-shale')
        require(rehearsal_row['volumes']['status'] == bound_row['volumes']['status']
                and rehearsal_row['eligible'] == bound_row['eligible'], '检查与试算的卷结论不一致')

        # 旧采样（仅许可区字段）：候选结构保持原样，仍能读出旧候选及原有含义。
        legacy = deepcopy(original)
        for volume in legacy['volumes']:
            volume.pop('attachments', None)
        legacy_id = client.request('snapshots', legacy)['id']
        legacy_view = client.request('inspect', dict(snapshot=legacy_id, pod='estuary/beacon-0'))
        legacy_row = next(item for item in legacy_view['candidates'] if item['node'] == 'tern-reed')
        require('volumes' not in legacy_row and set(legacy_row) == {'node', 'eligible', 'reasons'}
                and legacy_row['reasons'][0]['code'] == 'volume_zone', '旧卷许可字段的候选含义发生变化')
        return dict(shared=waiting, orphan=orphan, same_node=same_node,
                    blocked_at=bound_verdict['available_at'],
                    legacy_reason=legacy_row['reasons'][0])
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
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web', 'attachments') if kind == 'all' else (kind,)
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
