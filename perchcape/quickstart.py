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


def fill(client, sheet, reporter, stamp, rows):
    observations = []
    for step, status, extra in rows:
        observations.append(dict(step=step, status=status, observed_at=stamp, **extra))
    return client.request(f'runbooks/{sheet["runbook"]}/backfills',
                          sheet | dict(reporter=reporter, observations=observations))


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
    if kind == 'runbook':
        return runbook_flow(client, plan, first, second)
    raise RuntimeError(f'未知示例 {kind}')


def runbook_flow(client, plan, first, second):
    report = plan(first, second)
    derived = client.request('runbooks', dict(rehearsal=report['id']))
    key = derived['id']
    require(client.request(f'rehearsals/{report["id"]}/runbook')['id'] == key, '执行单不可由预演定位')
    sheet = client.request(f'runbooks/{key}/sheet')
    require((sheet['runbook'], sheet['rehearsal'], sheet['snapshot']) ==
            (key, report['id'], report['inputs']['snapshot']), '执行单来源不可追溯')
    require(sheet['ruleset'] == report['inputs']['ruleset']
            and derived['plan']['waves'] == report['inputs']['waves'],
            '执行单未保留原计划')
    require(all(row['status'] == 'pending' for row in sheet['observations']), '执行单应为待填状态')
    client.request(f'runbooks/{key}/backfills', sheet, 400)
    client.request(f'runbooks/{key}/backfills', sheet | dict(runbook='c' * 64), 400)

    ready = [('1:replacement_ready:estuary/beacon-0', 'done', dict(actual_node='heron-shale', actual_at='4')),
             ('1:replacement_ready:estuary/sounder-0', 'done', dict(actual_node='heron-shale', actual_at='2'))]
    created = [('1:replacement_created:estuary/beacon-0', 'done', dict(actual_node='heron-shale')),
               ('1:replacement_created:estuary/sounder-0', 'done', dict(actual_node='heron-shale'))]

    # Out of order: the later shift's readiness proof is imported first.
    third = fill(client, sheet, '班组丙', '2026-11-28T09:30:00+08:00', ready)
    require(third['view']['next_wave'] == 1 and not third['view']['waves'][1]['startable'],
            '仅确认就绪不应放行后续波')
    premature = next(row for row in third['view']['steps']
                     if row['id'] == '1:replacement_ready:estuary/beacon-0')
    require(premature['findings'] == ['prerequisite'], '缺少创建确认时应标记前置缺口')
    require(premature['blocking'] and not premature['sufficient'], '前置缺口不应算作已证实')
    duplicate = fill(client, sheet, '班组丙', '2026-11-28T09:30:00+08:00', ready)
    require(duplicate['backfill']['id'] == third['backfill']['id'], '重复回填未复用同一标识')
    require(duplicate['view'] == third['view'], '重复导入改变了当前状态')
    other_team = fill(client, sheet, '班组戊', '2026-11-28T09:30:00+08:00', ready)
    require(other_team['backfill']['id'] != third['backfill']['id'], '不同班组的回填应各留来源')
    require(other_team['view']['waves'] == third['view']['waves']
            and not other_team['view']['waves'][1]['startable'],
            '两个班组导入同一完成记录时提前放行')

    # The earlier shift only proves the replacements were created.
    second_backfill = fill(client, sheet, '班组乙', '2026-11-28T09:20:00+08:00', created)
    second_view = second_backfill['view']
    sounder_ready = next(row for row in second_view['steps']
                         if row['id'] == '1:replacement_ready:estuary/sounder-0')
    require(sounder_ready['sufficient'] and not sounder_ready['findings'],
            '创建确认之后就绪应足以推进')
    require(not second_view['waves'][0]['complete'] and not second_view['waves'][1]['startable'],
            '未确认撤离前不应放行后续波')

    # The oldest observation arrives last; its time still decides the merge.
    first_backfill = fill(client, sheet, '班组甲', '2026-11-28T09:10:00+08:00', [
        ('1:node_drained:gull-ink', 'done', dict(actual_node='gull-ink', actual_at='0')),
        ('1:daemon_retained:estuary/shore-watch', 'done', dict(actual_node='gull-ink'))])
    view = first_backfill['view']
    require(view['waves'][0]['complete'] and view['waves'][1]['startable'],
            '最新观察未推进到足以开始下一波')
    require(view['next_wave'] == 2 and {row['id'] for row in view['next']} >= {
        '2:node_drained:gull-sand', '2:replacement_created:estuary/beacon-1',
        '2:replacement_ready:estuary/beacon-1'}, '工作台未给出下一步动作')
    require(view['prediction'] == report['result'], '执行单改写了历史预测')
    require(len(view['lineage']['backfills']) == 4, '回填来源记录不完整')

    # A newer observation corrects the node and time recorded earlier.
    correction = fill(client, sheet, '班组丁', '2026-11-28T09:40:00+08:00', [
        ('1:replacement_ready:estuary/beacon-0', 'done',
         dict(actual_node='tern-reed', actual_at='5', note='实际落在替身池'))])
    corrected = correction['view']
    beacon = next(row for row in corrected['steps']
                  if row['id'] == '1:replacement_ready:estuary/beacon-0')
    require(beacon['actual_node'] == 'tern-reed' and beacon['actual_at'] == '5'
            and beacon['superseded'] == 1 and beacon['corrected'], '新观察未覆盖旧记录')
    require({'node_drift', 'time_drift'} <= set(beacon['findings']), '节点或时间纠正未被标记')
    require(any(row['id'] == beacon['id'] for row in corrected['recheck']), '纠正未进入重新核对')
    require(not corrected['waves'][0]['complete'] and not corrected['waves'][1]['startable'],
            '未核对的漂移不应放行下一波')
    require(corrected['prediction'] == report['result'], '历史预测被纠正改写')
    reporters = [entry['reporter'] for entry in corrected['lineage']['backfills']]
    require(reporters[:2] == ['班组甲', '班组乙'] and reporters[-1] == '班组丁'
            and set(reporters[2:4]) == {'班组丙', '班组戊'}, '来源顺序不可追溯')
    require(reporters != ['班组丙', '班组戊', '班组乙', '班组甲', '班组丁'],
            '来源顺序按导入而非观察排列')

    # A later reviewer confirms the corrected node and time, clearing the block.
    cleared = fill(client, sheet, '班组丁', '2026-11-28T09:50:00+08:00', [
        ('1:replacement_ready:estuary/beacon-0', 'done',
         dict(actual_node='tern-reed', actual_at='5', review=True))])['view']
    beacon = next(row for row in cleared['steps']
                  if row['id'] == '1:replacement_ready:estuary/beacon-0')
    require(beacon['reviewed'] and not beacon['blocking'], '复核后仍被阻断')
    require(cleared['waves'][0]['complete'] and cleared['waves'][1]['startable'],
            '复核后未放行下一波')
    require(beacon['superseded'] == 1 and len(beacon['history']) == 4,
            '复核记录未保留被覆盖的历史')
    require(not any(row['id'] == beacon['id'] for row in cleared['recheck']),
            '已复核的纠正仍留在重新核对')

    bundle = client.request(f'runbooks/{key}/bundle')
    require(bundle['evidence']['rehearsal'] == report['id'] and bundle['view'] == cleared,
            '可携证据与工作台当前状态不同')
    again = fill(client, sheet, '班组乙', '2026-11-28T09:20:00+08:00', created)
    require(again['view'] == cleared, '重新导入较早回填改变了最终状态')
    require(again['view']['next_wave'] == 2, '重新导入改变了下一步')
    require(client.request(f'rehearsals/{report["id"]}/replay')['matches'], '历史预演不再可复算')
    return {'runbook': key, 'status': cleared['status'], 'next_wave': cleared['next_wave'],
            'backfills': len(cleared['lineage']['backfills']),
            'recheck': [row['id'] for row in cleared['recheck']]}


def demonstrate(kind):
    names = ('snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
             'wave-run', 'plan', 'risk', 'archive', 'web', 'runbook') if kind == 'all' else (kind,)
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
