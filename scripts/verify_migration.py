#!/usr/bin/env python3
"""Schema 1 → Schema 2 迁移验收脚本（以 python3 -I 运行）。

覆盖：
1. 新旧读取：Schema 1 原样冻结、Schema 2 带单位资源量与显式卷绑定受理；
2. 无歧义迁移与须补采迁移两类快照，及引用它们的历史档案复算；
3. 升级幂等、老证据不被覆盖、新快照可经 provenance/lineage 追溯老证据；
4. 等价 CPU/内存数值在不同单位下对比不产生差异；
5. 同名换 UID 识别为重建，旧计划始终绑定旧摘要，不会静默切到新 ID；
6. 补采恢复路径与非法补录/非法单位的失败处理。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from perchcape.api import API  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.errors import InputError, MissingError  # noqa: E402
from perchcape.store import Store  # noqa: E402

FIXTURES = ROOT / 'examples' / 'migration'
RESULTS = []


def check(name, condition, detail=''):
    if not condition:
        raise AssertionError(f'验收失败：{name} {detail}')
    RESULTS.append(name)


def load(name):
    return json.loads((FIXTURES / name).read_bytes())


def expect_input_error(api, verb, route, payload, snippet):
    try:
        api.route(verb, route, payload)
    except InputError as exc:
        check(f'拒绝非法输入：{snippet}', snippet in str(exc), str(exc))
        return
    raise AssertionError(f'应拒绝输入：{snippet}')


def main():
    with tempfile.TemporaryDirectory(prefix='perchcape-migrate-') as directory:
        api = API(Archive(Store(directory)))

        # ---------- 1. 旧读取：两份 Schema 1 原样冻结 ----------
        clearwater_s1 = load('clearwater.json')
        kilnfield_s1 = load('kilnfield.json')
        s1_clear = api.route('POST', 'snapshots', clearwater_s1)
        s1_kiln = api.route('POST', 'snapshots', kilnfield_s1)
        id_clear1, id_kiln1 = s1_clear['id'], s1_kiln['id']
        check('Schema 1 清水湾冻结版本', s1_clear['schema'] == 1)
        check('Schema 1 窑场冻结版本', s1_kiln['schema'] == 1)
        check('旧字段保留无单位整数', s1_clear['nodes'][0]['capacity']['cpu'] == 1600
              and s1_clear['pods'][0]['request']['memory'] == 512)

        # 重新排序输入得到同一摘要（规范化契约不变）
        reordered = dict(clearwater_s1, pods=list(reversed(clearwater_s1['pods'])))
        check('Schema 1 规范化摘要稳定', api.route('POST', 'snapshots', reordered)['id'] == id_clear1)

        # ---------- 2. 引用它们的历史档案 ----------
        plan_clear = [{'nodes': ['cove-ink'], 'wait': 0}]
        plan_kiln = [{'nodes': ['kiln-a'], 'wait': 0}]
        archive_clear1 = api.route('POST', 'rehearsals',
                                   {'snapshot': id_clear1, 'waves': plan_clear})
        archive_kiln1 = api.route('POST', 'rehearsals',
                                  {'snapshot': id_kiln1, 'waves': plan_kiln})
        replay_clear1 = api.route('GET', f'rehearsals/{archive_clear1["id"]}/replay')
        replay_kiln1 = api.route('GET', f'rehearsals/{archive_kiln1["id"]}/replay')
        check('清水湾旧档案可复算', replay_clear1['matches'] and replay_clear1['schema'] == 1)
        check('窑场旧档案可复算', replay_kiln1['matches'] and replay_kiln1['schema'] == 1)

        # ---------- 3. 无歧义迁移：清水湾升级 ----------
        upgraded_clear = api.route('POST', 'snapshots/upgrade', {'snapshot': id_clear1})
        id_clear2 = upgraded_clear['id']
        check('升级后为 Schema 2', upgraded_clear['schema'] == 2)
        check('升级产生新摘要且不覆盖旧快照', id_clear2 != id_clear1
              and api.route('GET', f'snapshots/{id_clear1}')['schema'] == 1)
        check('无绑定缺口', upgraded_clear['collection_required'] == [])
        provenance = upgraded_clear['provenance']
        check('provenance 指向老证据', provenance['origin_snapshot'] == id_clear1
              and provenance['source_snapshot'] == id_clear1 and provenance['operation'] == 'upgrade')
        check('provenance 记录原单位', provenance['units'] == {'cpu': 'm', 'memory': 'MiB', 'slots': 'count'})
        check('CPU 以带单位字段表达', upgraded_clear['nodes'][0]['capacity']['cpu']
              == {'amount': '1600', 'unit': 'm'})

        # 升级幂等：同一老证据永远得到同一新快照
        again = api.route('POST', 'snapshots/upgrade', {'snapshot': id_clear1})
        check('升级幂等', again['id'] == id_clear2)

        # 新读取：Schema 2 快照可直接取回，lineage 可追到老证据
        lineage = api.route('GET', f'snapshots/{id_clear2}/lineage')
        check('lineage 追到老证据与原单位', lineage['ancestors'][0]['snapshot'] == id_clear1
              and lineage['ancestors'][0]['units']['cpu'] == 'm'
              and lineage['origin_snapshot'] == id_clear1)

        # 同一计划在 Schema 2 上复算结论与 Schema 1 完全一致
        archive_clear2 = api.route('POST', 'rehearsals',
                                   {'snapshot': id_clear2, 'waves': plan_clear})
        check('升级后复算结论一致', archive_clear2['result'] == archive_clear1['result'])
        check('Schema 2 档案可复算',
              api.route('GET', f'rehearsals/{archive_clear2["id"]}/replay')['matches'])
        bundle = api.route('GET', f'rehearsals/{archive_clear2["id"]}/bundle')
        check('证据包含快照与血缘', bundle['snapshot']['schema'] == 2
              and bundle['lineage']['provenance']['origin_snapshot'] == id_clear1)

        # ---------- 4. 等价数值、不同单位 ----------
        native = _native_with_other_units(upgraded_clear)
        native_id = api.route('POST', 'snapshots', native)['id']
        cross_units = api.route('POST', 'compare', {'left': id_clear2, 'right': native_id})
        check('跨单位 CPU/内存对比无差异', cross_units['changes']['nodes'] == []
              and cross_units['changes']['pods'] == [])
        cross_schema = api.route('POST', 'compare', {'left': id_clear1, 'right': id_clear2})
        check('跨 Schema 对比带版本号', cross_schema['schema'] == [1, 2])
        check('跨 Schema 资源量等价', cross_schema['changes']['nodes'] == [])
        check('跨 Schema 仅报卷绑定新字段',
              all(set(entry['fields']) == {'volume_binding'}
                  for entry in cross_schema['changes']['pods']))

        # 非法单位/浮点/非整数换算
        bad_float = json.loads(json.dumps(native))
        bad_float['nodes'][0]['capacity']['cpu'] = {'amount': 1.6, 'unit': 'core'}
        expect_input_error(api, 'POST', 'snapshots', bad_float, '数字字符串或整数')
        bad_unit = json.loads(json.dumps(native))
        bad_unit['nodes'][0]['capacity']['cpu'] = {'amount': '1.6', 'unit': 'nano'}
        expect_input_error(api, 'POST', 'snapshots', bad_unit, 'unit 必须是')
        bad_fraction = json.loads(json.dumps(native))
        bad_fraction['pods'][0]['request']['cpu'] = {'amount': '0.0001', 'unit': 'core'}
        expect_input_error(api, 'POST', 'snapshots', bad_fraction, '换算到基准单位后必须为整数')
        bad_binding = json.loads(json.dumps(native))
        bad_binding['pods'][0]['volume_binding'] = 'absent'
        expect_input_error(api, 'POST', 'snapshots', bad_binding, '不能标记为未引用卷')

        # ---------- 5. 同名换 UID 识别为重建 ----------
        rebuilt = json.loads(json.dumps(native))
        rebuilt['nodes'][0]['uid'] = 'node-cove-ink-2-rebuilt'
        rebuilt_id = api.route('POST', 'snapshots', rebuilt)['id']
        rebuild_diff = api.route('POST', 'compare', {'left': id_clear2, 'right': rebuilt_id})
        node_rows = {row['key']: row for row in rebuild_diff['changes']['nodes']}
        check('同名换 UID 标记 replaced', node_rows['cove-ink']['status'] == 'replaced'
              and node_rows['cove-ink']['fields']['uid']
              == ['node-cove-ink-1', 'node-cove-ink-2-rebuilt'])

        # 旧计划始终绑定旧摘要：不存在的快照 ID 直接 404，不会落到新对象上
        try:
            api.route('POST', 'rehearsals',
                      {'snapshot': 'f' * 64, 'waves': plan_clear})
            raise AssertionError('未知快照应被拒绝')
        except MissingError:
            RESULTS.append('未知快照引用被拒绝，旧计划不会静默切换')
        # 升级后旧档案仍按旧输入复算
        check('旧档案升级后仍绑定 Schema 1 输入',
              api.route('GET', f'rehearsals/{archive_clear1["id"]}/replay')['schema'] == 1)

        # ---------- 6. 须补采迁移：窑场 ----------
        upgraded_kiln = api.route('POST', 'snapshots/upgrade', {'snapshot': id_kiln1})
        id_kiln2 = upgraded_kiln['id']
        expected_missing = sorted(f'kilnfield/{name}'
                                  for name in ('kiln-watch', 'pulse-0', 'pulse-1'))
        check('空卷列表保守标记 unknown', upgraded_kiln['collection_required'] == expected_missing)
        check('卷绑定三态显式表达',
              {pod['volume_binding'] for pod in upgraded_kiln['pods']} == {'unknown'})
        expect_input_error(api, 'POST', 'rehearsals',
                           {'snapshot': id_kiln2, 'waves': plan_kiln}, '须先补采')
        inspect = api.route('POST', 'inspect',
                            {'snapshot': id_kiln2, 'pod': 'kilnfield/pulse-0'})
        codes = {reason['code'] for candidate in inspect['candidates']
                 for reason in candidate['reasons']}
        check('未采绑定期候选全部不可落位', 'volume_binding_unknown' in codes
              and all(not candidate['eligible'] for candidate in inspect['candidates']))
        # 老 Schema 1 档案不受新门禁影响，仍可复算
        check('须补采不影响旧档案复算',
              api.route('GET', f'rehearsals/{archive_kiln1["id"]}/replay')['matches'])

        # ---------- 7. 补采恢复 ----------
        attestations = [{'namespace': 'kilnfield', 'name': name, 'binding': 'absent'}
                        for name in ('pulse-0', 'pulse-1', 'kiln-watch')]
        completed = api.route('POST', 'snapshots/supplement',
                              {'snapshot': id_kiln2, 'bindings': attestations})
        id_kiln3 = completed['id']
        check('补采后无缺口', completed['collection_required'] == []
              and {pod['volume_binding'] for pod in completed['pods']} == {'absent'})
        check('补采血缘保留最初老证据',
              completed['provenance']['operation'] == 'supplement'
              and completed['provenance']['origin_snapshot'] == id_kiln1
              and completed['provenance']['source_snapshot'] == id_kiln2)
        check('补采记录可核对',
              [row['name'] for row in completed['provenance']['attested']]
              == ['kiln-watch', 'pulse-0', 'pulse-1'])
        completed_lineage = api.route('GET', f'snapshots/{id_kiln3}/lineage')
        check('补采后血缘链可追', completed_lineage['ancestors'][0]['operation'] == 'supplement'
              and completed_lineage['origin_snapshot'] == id_kiln1)
        archive_kiln3 = api.route('POST', 'rehearsals',
                                  {'snapshot': id_kiln3, 'waves': plan_kiln})
        check('补采后复算结论与旧档案一致',
              archive_kiln3['result'] == archive_kiln1['result'])

        # 补采失败路径
        expect_input_error(api, 'POST', 'snapshots/supplement',
                           {'snapshot': id_clear2, 'bindings': attestations}, '待补采')
        wrong_binding = [{'namespace': 'kilnfield', 'name': 'pulse-0', 'binding': 'bound'}]
        expect_input_error(api, 'POST', 'snapshots/supplement',
                           {'snapshot': id_kiln2, 'bindings': wrong_binding}, '没有引用卷')
        unknown_pod = [{'namespace': 'kilnfield', 'name': 'ghost', 'binding': 'absent'}]
        expect_input_error(api, 'POST', 'snapshots/supplement',
                           {'snapshot': id_kiln2, 'bindings': unknown_pod}, '不是待补采')
        expect_input_error(api, 'POST', 'snapshots/supplement',
                           {'snapshot': id_kiln3, 'bindings': attestations}, '无需补录')

        # 摘要防篡改：同摘要下内容被替换时，读取触发完整性冲突
        stored = api.archive.store
        stored.put('snapshots', 'a' * 64, {'tampered': True})
        try:
            api.route('GET', f"snapshots/{'a' * 64}")
            raise AssertionError('篡改证据应触发完整性冲突')
        except Exception as exc:  # noqa: BLE001
            check('篡改快照触发完整性保护', type(exc).__name__ == 'IntegrityError', str(exc))

    print(json.dumps({'checked': len(RESULTS), 'items': RESULTS}, ensure_ascii=False, indent=2))
    print(f'OK：{len(RESULTS)} 项迁移验收全部通过')


def _native_with_other_units(snapshot2):
    """构造原生 Schema 2 快照：CPU 改用核、内存改用 GiB，数值与原毫核/MiB 等价。"""
    from decimal import Decimal
    data = json.loads(json.dumps(snapshot2))
    data.pop('provenance', None)

    def convert(quantity, factor, new_unit):
        value = (Decimal(quantity['amount']) / factor).normalize()
        text = format(value, 'f').rstrip('0').rstrip('.')
        return {'amount': text or '0', 'unit': new_unit}

    for node in data['nodes']:
        node['capacity']['cpu'] = convert(node['capacity']['cpu'], 1000, 'core')
        node['capacity']['memory'] = convert(node['capacity']['memory'], 1024, 'GiB')
    for pod in data['pods']:
        pod['request']['cpu'] = convert(pod['request']['cpu'], 1000, 'core')
        pod['request']['memory'] = convert(pod['request']['memory'], 1024, 'GiB')
    return data


if __name__ == '__main__':
    main()
