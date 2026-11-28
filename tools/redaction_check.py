#!/usr/bin/env python3
"""脱敏资料包的有界主流程检查（不依赖 HTTP，隔离模式可运行）。

覆盖：
* 跨命名空间同名卷在三种披露范围下得到不同别名，且卷区相等类保留；
* 预算阻断与 no_placement 两类阻断的结论、候选集合与落位证据复算一致；
* 最小披露的标签/区域/污点令牌化不破坏选择器匹配；
* 原始名称不得在脱敏资料中泄漏；
* 资料包被篡改后离线验证必须失败。
"""
import json
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from perchcape.archive import Archive
from perchcape.canonical import encode
from perchcape.redaction import NECESSITY, PROFILES, build_bundle, verify_bundle
from perchcape.store import Store

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    raw = json.loads((ROOT / 'examples' / 'crosswater.json').read_bytes())
    with TemporaryDirectory(prefix='perchcape-redaction-') as directory:
        archive = Archive(Store(directory))
        snap = archive.freeze(raw)
        # 场景一：预算阻断（两个 beacon 各只剩一个可驱逐就绪副本，min_available=2）。
        budget_block = archive.record(
            snap['id'], {'snapshot': snap['id'], 'waves': [{'nodes': ['inlet-north'], 'wait': 0}]}, {})
        require(budget_block['result']['status'] == 'blocked', '示例应触发预算阻断')
        require(budget_block['result']['waves'][0]['blocker']['code'] == 'budget', '阻断码应为 budget')
        # 场景二：卷区与容量共同造成的 no_placement。
        # basin/beacon-0 受卷区限制只能落 bay-east；占走机位后，probe-0 在余量预留后无节点可去。
        no_place = archive.record(
            snap['id'], {'snapshot': snap['id'], 'waves': [{'nodes': ['inlet-south'], 'wait': 0}]},
            {'reserves': {'bay-east': {'cpu': 1800}, 'inlet-north': {'cpu': 2000},
                          'bay-west': {'cpu': 1600}}})
        require(no_place['result']['status'] == 'blocked', '压力变体应触发落位阻断')
        require(no_place['result']['waves'][0]['blocker']['code'] == 'no_placement', '阻断码应为 no_placement')

        bundles = {}
        for rehearsal in (budget_block, no_place):
            for profile in PROFILES:
                bundle = build_bundle(archive, rehearsal['id'], profile)
                report = verify_bundle(bundle)
                require(report['ok'], f'{profile} 资料包离线验证失败：'
                        + ', '.join(c['check'] for c in report['checks'] if not c['ok']))
                require(not report['leaks'], f'{profile} 存在原始值泄漏')
                bundles[(rehearsal['id'], profile)] = bundle

        minimum = bundles[(budget_block['id'], 'minimum')]
        standard = bundles[(budget_block['id'], 'standard')]
        full = bundles[(budget_block['id'], 'full')]

        # 跨命名空间同名卷：ledger 在两个命名空间必须得到不同别名。
        volume_aliases = minimum['aliases']['scoped']['volumes']
        inlet_ledger = volume_aliases['inlet/ledger']
        basin_ledger = volume_aliases['basin/ledger']
        require(inlet_ledger != basin_ledger, '跨命名空间同名卷别名冲突，可能错连卷')
        redacted_volumes = {f"{v['namespace']}/{v['name']}": v['zones']
                            for v in minimum['redacted']['snapshot']['volumes']}
        ns_map = minimum['aliases']['namespaces']
        inlet_key = f"{ns_map['inlet']}/{inlet_ledger}"
        basin_key = f"{ns_map['basin']}/{basin_ledger}"
        require(inlet_key in redacted_volumes and basin_key in redacted_volumes, '脱敏卷引用断链')
        # 两个 ledger 的允许区原值不同，令牌化后仍必须不同（相等类保留）。
        require(redacted_volumes[inlet_key] != redacted_volumes[basin_key], '卷区相等类被破坏')

        # 三种范围的阻断结论与逐波状态完全一致。
        conclusions = {profile: bundles[(budget_block['id'], profile)]['verification']['conclusion']
                       for profile in PROFILES}
        require(all(c['status'] == 'blocked' and c['blocker_codes'] == ['budget']
                    for c in conclusions.values()), '不同范围的阻断结论不一致')
        no_place_conclusions = {profile: bundles[(no_place['id'], profile)]['verification']['conclusion']
                                for profile in PROFILES}
        require(all(c['blocker_codes'] == ['no_placement'] for c in no_place_conclusions.values()),
                'no_placement 结论在脱敏后改变')

        # 最小披露确实令牌化，标准披露保留区域与标签原文。
        require(all(name.startswith('zone-') for name in minimum['aliases']['zones'].values()),
                '最小披露未令牌化区域')
        require(set(minimum['aliases']['zones']) == {'北区', '南区', '西区', '东区'}, '区域相等类缺失')
        require(standard['aliases']['zones']['北区'] == '北区', '标准披露应保留区域原文')
        require(full['aliases']['nodes']['inlet-north'] == 'inlet-north', '完整披露不应换名')
        require(minimum['redacted']['snapshot']['label'].startswith('redacted-snapshot-'),
                '快照标记未脱敏')

        # 必要性矩阵完整，且预算/容量类在所有范围都标记为保留。
        fields = {row['field'] for row in minimum['necessity']}
        require(fields == {row['field'] for row in NECESSITY}, '必要性矩阵不完整')
        for row in minimum['necessity']:
            if row['field'] in ('resources', 'budget_numbers', 'modes'):
                require(all(row['profiles'][p] == 'retain' for p in PROFILES),
                        f'{row["field"]} 必须在所有范围保留')

        # 候选集合证据：归一化后逐 Pod 逐节点一致（资格与原因码），与名称无关。
        check = minimum['verification']
        require(check['candidates_match'] and check['replay_matches'],
                '脱敏前后候选集合关系或复算结果不一致')
        # 通过别名表从原名定位脱敏后的 Pod 与节点。
        pod_alias = minimum['aliases']['scoped']['pods']
        ns_alias = minimum['aliases']['namespaces']
        def redacted_pod(source_key):
            namespace, _, name = source_key.partition('/')
            return f'{ns_alias[namespace]}/{pod_alias[source_key]}'
        probe_key = redacted_pod('inlet/probe-0')
        beacon0_key = redacted_pod('inlet/beacon-0')
        probe = next(row for row in check['candidate_checks'] if row['pod'] == probe_key)
        node_names = {row['node'] for row in probe['candidates']}
        require(node_names == set(minimum['aliases']['nodes'].values()), '候选节点集合缺失')
        # 卷区原因码必须保留：inlet/beacon-0 的卷只能落北区/东区，西/南节点应带 volume_zone。
        beacon0 = next(row for row in check['candidate_checks'] if row['pod'] == beacon0_key)
        codes_by_node = {row['node']: row['reason_codes'] for row in beacon0['candidates']}
        require(any('volume_zone' in codes for codes in codes_by_node.values()),
                '卷区硬条件证据在脱敏后丢失')

        # 篡改资料包后验证必须识别。
        tampered = deepcopy(minimum)
        tampered['redacted']['snapshot']['nodes'][0]['capacity']['cpu'] += 100
        tampered_report = verify_bundle(tampered)
        require(not tampered_report['ok'], '篡改快照后验证应失败')
        tampered_evidence = deepcopy(minimum)
        tampered_evidence['redacted']['evidence']['result']['status'] = 'completed'
        require(not verify_bundle(tampered_evidence)['ok'], '篡改证据后验证应失败')
        # 泄漏扫描：把原始节点名塞回脱敏快照必须被检出。
        leaked = deepcopy(minimum)
        leaked['redacted']['snapshot']['nodes'][0]['name'] = 'inlet-north'
        leaked_report = verify_bundle(leaked)
        require(leaked_report['leaks'] == ['inlet-north'], '泄漏扫描未检出原始节点名')
        require(not leaked_report['ok'], '存在泄漏时验证应失败')

    print(json.dumps(dict(workflow='redaction', profiles=list(PROFILES),
                          scenarios=('budget', 'no_placement'), checks='passed'),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
