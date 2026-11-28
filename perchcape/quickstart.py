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

    def raw(self, route, headers=None, status=200):
        try:
            result = urlopen(Request(self.url + PREFIX + route, headers=headers or {}), timeout=5)
        except HTTPError as err:
            result = err
        with result:
            if result.status != status:
                raise RuntimeError(f'{route} 期望 HTTP {status}，实际 HTTP {result.status}')
            return {'body': result.read(), 'headers': result.headers}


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
        require('handover-create' in html and 'handover-list' in html, '交接包导出入口缺失')
        handover = client.request('handovers', {'rehearsals': [record['id']]})
        require(handover['id'] in client.request('handovers')['ids'], '交接清单无法在工作台发现')
        return {'page': '节点撤离预演', 'evidence': found, 'handover': handover['id']}
    if kind == 'handover':
        first_report = plan(first)
        second_report = plan(first, second)
        ids = [first_report['id'], second_report['id']]
        handover = client.request('handovers', {'rehearsals': ids, 'label': '夜班交接'})
        # 选择时刻冻结：相同选择（任意顺序）得到同一清单，与后续新档案无关
        same = client.request('handovers', {'rehearsals': list(reversed(ids)), 'label': '夜班交接'})
        require(same['id'] == handover['id'], '交接清单没有按选择内容冻结')
        snapshot_ids = {member['id'] for member in handover['members'] if member['kind'] == 'snapshots'}
        require(len(snapshot_ids) == 1, '共用快照没有去重')
        # 小包快速核对：状态端点给出每个成员的字节数与摘要
        status = client.request(f'handovers/{handover["id"]}')
        require(status['size'] > 0 and all(m['sha256'] and m['size'] > 0 for m in status['members']),
                '交接状态缺少成员核对信息')
        # 大包按 Range 分段取回，拼回后与整包逐字节一致
        full = client.raw(f'handovers/{handover["id"]}/package')
        head = client.raw(f'handovers/{handover["id"]}/package', {'Range': f'bytes=0-{511}'}, 206)
        tail = client.raw(f'handovers/{handover["id"]}/package', {'Range': f'bytes=512-'}, 206)
        require(head['body'] + tail['body'] == full['body'], 'Range 续传拼回的包与整包不同')
        require(full['headers'].get('Accept-Ranges') == 'bytes', '大包没有声明可续传')
        # 无法满足的区间明确返回 416，而不是静默重发整包
        client.raw(f'handovers/{handover["id"]}/package',
                   {'Range': f'bytes={status["size"] + 99}-'}, 416)
        # 演练继续写入不会改变已冻结清单的范围
        plan(dict(nodes=['rail-mist']))
        frozen = client.request(f'handovers/{handover["id"]}')
        require(frozen['members'] == status['members'], '新档案改变了已冻结的交接范围')
        # 接收者用包内校验器独立核对并复算其中任一档案
        import os, subprocess, sys, tempfile, zipfile
        with tempfile.TemporaryDirectory(prefix='perchcape-handover-') as received:
            package_path = os.path.join(received, 'handover.zip')
            with open(package_path, 'wb') as package_file:
                package_file.write(full['body'])
            with zipfile.ZipFile(package_path) as package:
                verifier_path = os.path.join(received, 'verify_handover.py')
                with open(verifier_path, 'wb') as verifier_file:
                    verifier_file.write(package.read('verify_handover.py'))
            env = dict(os.environ, PYTHONPATH=os.getcwd())
            checked = subprocess.run([sys.executable, verifier_path, package_path],
                                     capture_output=True, text=True, env=env, timeout=15)
            require(checked.returncode == 0, f'交接包核对失败: {checked.stderr}')
            replayed = subprocess.run([sys.executable, verifier_path, package_path,
                                       '--replay', first_report['id']],
                                      capture_output=True, text=True, env=env, timeout=15)
            require(replayed.returncode == 0, f'独立复算失败: {replayed.stderr}')
        # 非法选择分别得到 400（空/重复/格式错）与 404（档案不存在）
        client.request('handovers', {'rehearsals': []}, 400)
        client.request('handovers', {'rehearsals': [ids[0], ids[0]]}, 400)
        client.request('handovers', {'rehearsals': ['not-a-digest']}, 400)
        client.request('handovers', {'rehearsals': ['b' * 64]}, 404)
        return {'id': handover['id'], 'members': len(handover['members']),
                'snapshots': len(snapshot_ids), 'size': status['size']}
    raise RuntimeError(f'未知示例 {kind}')


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'handover', 'web') if kind == 'all' else (kind,)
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
