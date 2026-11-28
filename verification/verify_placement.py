#!/usr/bin/env python3
"""栖岬整波落位独立校验器（可反复运行的验证工件）。

它把“输入必然受阻 / 策略遗漏 / 提交状态错误”三类结论严格分开：

* input_blocked  —— 独立穷举器完整枚举后判定 infeasible，输入本身无整波解；
* strategy_miss  —— 穷举器判定 feasible，但生产贪心 assign 返回 no_placement，
                    即当前贪心选择没找到排法，而不是无解；
* submit_error   —— 生产试算入口在失败时留下了半波动作、污染了后续波状态，
                    或穷举 infeasible 时生产却声称成功（结论冲突）。

另设 agree_feasible 表示穷举与贪心都成功，并对贪心每个落点做独立约束复核。

用法：
    python3 -I verify_placement.py                # 运行全部手写案例 + 模糊扫描
    python3 -I verify_placement.py --fuzz 120     # 自定义模糊实例数量
    python3 -I verify_placement.py --fixtures DIR # 指定 fixture 目录

报告同时写入 verification/reports/（JSON 与 Markdown），并在 stdout 打印摘要。
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from copy import deepcopy
from pathlib import Path

# 让脚本在任意工作目录下都能找到仓库根与 verification 包。
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from perchcape import RULESET  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.snapshot import read as read_snapshot  # noqa: E402
from perchcape.store import Store  # noqa: E402

import fuzzgen  # noqa: E402
from production_adapter import (  # noqa: E402
    greedy_assign, inventory_after, run_production_rehearsal, state_inventory)
from solver import ExhaustiveSolver, Request, _request, _selector_matches, _taints_ok, _volume_ok  # noqa: E402

VERDICT_INPUT_BLOCKED = 'input_blocked'
VERDICT_STRATEGY_MISS = 'strategy_miss'
VERDICT_SUBMIT_ERROR = 'submit_error'
VERDICT_AGREE_FEASIBLE = 'agree_feasible'
VERDICT_AGREE_INFEASIBLE = 'agree_infeasible'
VERDICT_INDETERMINATE = 'indeterminate'

FUZZ_NODE_LIMIT = 200_000


def _apply_patch(snapshot, patch):
    """按 fixture 声明的 alteration 生成对照快照。"""
    if 'gamma_cpu_delta' in patch or 'gamma_memory_delta' in patch:
        for node in snapshot['nodes']:
            if node['name'] == 'gamma-room':
                node['capacity']['cpu'] += patch.get('gamma_cpu_delta', 0)
                node['capacity']['memory'] += patch.get('gamma_memory_delta', 0)
    for node_name, delta in patch.get('node_cpu_add', {}).items():
        for node in snapshot['nodes']:
            if node['name'] == node_name:
                node['capacity']['cpu'] += delta
    for key, zone in patch.get('volume_zone_add', {}).items():
        namespace, name = key.split('/')
        for volume in snapshot['volumes']:
            if volume['namespace'] == namespace and volume['name'] == name:
                if zone not in volume['zones']:
                    volume['zones'] = sorted(volume['zones'] + [zone])
    return snapshot


def _independently_validate_assignment(snapshot, targets, pressure, assignment):
    """用独立约束逐条复核某个完整落位（包括生产贪心给出的落位）。"""
    parsed = read_snapshot(snapshot)
    nodes = {n['name']: n for n in parsed.data['nodes']}
    volumes = parsed.by('volumes')
    used = {name: Request(0, 0, 0) for name in nodes}
    # 先计入非常驻以外的原始占用（未撤离节点上的 Pod 与 daemon）。
    for pod in parsed.data['pods']:
        if not (pod['node'] in set(targets) and pod['mode'] == 'managed'):
            used[pod['node']] = used[pod['node']] + _request(pod)
    reserves = {name: Request(v.get('cpu', 0), v.get('memory', 0), v.get('slots', 0))
                for name, v in (pressure.get('reserves') or {}).items()}
    offline = set(pressure.get('offline', ()))
    errors = []
    moving_keys = {f"{p['namespace']}/{p['name']}": p
                   for p in parsed.data['pods']
                   if p['node'] in set(targets) and p['mode'] == 'managed'}
    if set(assignment) != set(moving_keys):
        errors.append(f'落位 Pod 集合不一致: 缺 {set(moving_keys) - set(assignment)} '
                      f'多 {set(assignment) - set(moving_keys)}')
    for key, node_name in assignment.items():
        pod = moving_keys.get(key)
        if pod is None:
            continue
        node = nodes.get(node_name)
        if node is None:
            errors.append(f'{key} 落到未知节点 {node_name}')
            continue
        if node_name in set(targets) or node_name in offline or not node['schedulable']:
            errors.append(f'{key} 落到关闭/撤离/离线节点 {node_name}')
        if not _selector_matches(node['labels'], pod['node_selector']):
            errors.append(f'{key} 违反 node_selector')
        if not _taints_ok(pod, node):
            errors.append(f'{key} 未容忍污点 {node["taints"]}')
        if not _volume_ok(pod, node, volumes):
            errors.append(f'{key} 违反卷区约束')
        used[node_name] = used[node_name] + _request(pod)
    for name, amount in used.items():
        node = nodes[name]
        free = Request(node['capacity']['cpu'], node['capacity']['memory'],
                       node['capacity']['slots']) - amount - reserves.get(
            name, Request(0, 0, 0))
        if free.cpu < 0 or free.memory < 0 or free.slots < 0:
            errors.append(f'节点 {name} 超卖: 剩余 {free}')
    return errors


def run_case(label, snapshot, targets, pressure, expect=None, expect_greedy=None,
             note='', fuzz_seed=None, node_limit=None):
    parsed = read_snapshot(snapshot)
    solver = ExhaustiveSolver(parsed.data, targets, pressure)
    # 静态候选必须在搜索改变资源板之前抓取，才能反映输入本身的候选情况。
    candidates = solver.static_candidates()
    every_pod_has_candidate = all(bool(row) for row in candidates.values())
    exhaustive_status, assignment, stats = solver.solve(node_limit)

    prod = greedy_assign(parsed.data, targets, pressure)
    greedy_blocked = prod['blocker'] is not None

    # 生产试算入口：完整波次模拟，检查失败时是否提交半波。
    sim = run_production_rehearsal(parsed.data, [{'nodes': list(targets), 'wait': 0}], pressure)
    wave0 = sim['waves'][0]
    baseline_inventory = state_inventory(parsed.data, pressure)
    submit_findings = _submission_findings(sim, wave0, baseline_inventory, parsed)

    # 多波核对：第一波阻断时，第二波必须 skipped 且无动作，drained 必须回滚。
    multi_wave = _multi_wave_guard(parsed.data, targets, pressure)
    submit_findings.extend(multi_wave['findings'])

    if exhaustive_status == 'unknown':
        # 搜索达到节点上限，独立证据无法定论；这不是产品缺陷，但要显式标出，
        # 不能与“确定可行/无解”混为一谈。
        verdict = VERDICT_INDETERMINATE
    elif exhaustive_status == 'infeasible' and greedy_blocked:
        verdict = VERDICT_AGREE_INFEASIBLE if expect is None else VERDICT_INPUT_BLOCKED
    elif exhaustive_status == 'feasible' and greedy_blocked:
        verdict = VERDICT_STRATEGY_MISS
    elif exhaustive_status == 'feasible' and not greedy_blocked:
        verdict = VERDICT_AGREE_FEASIBLE
    else:
        verdict = VERDICT_SUBMIT_ERROR
        submit_findings.append('穷举判定 infeasible 但生产贪心声称放置成功，结论冲突')

    assignment_errors = []
    if exhaustive_status == 'feasible' and not greedy_blocked:
        greedy_assignment = {m['pod']: m['to_node'] for m in prod['moves']}
        assignment_errors = _independently_validate_assignment(
            snapshot, targets, pressure, greedy_assignment)
        if assignment_errors:
            verdict = VERDICT_SUBMIT_ERROR
            submit_findings.extend(f'贪心落位不合法: {e}' for e in assignment_errors)

    return {
        'label': label, 'note': note, 'fuzz_seed': fuzz_seed,
        'verdict': verdict,
        'expect': expect, 'expect_greedy': expect_greedy,
        'expectation_met': _expectation_met(verdict, expect, expect_greedy, exhaustive_status),
        'exhaustive': {
            'status': exhaustive_status, 'assignment': assignment,
            'stats': stats, 'candidates_per_pod': candidates,
            'every_pod_has_candidate': every_pod_has_candidate,
        },
        'production_greedy': {
            'blocked': greedy_blocked, 'blocker_code': prod['blocker_code'],
            'blocked_pod': prod['blocked_pod'], 'attempted': prod['attempted'],
            'moves': prod['moves'],
        },
        'production_rehearsal': {
            'overall_status': sim['status'],
            'wave_status': wave0['status'],
            'wave_moves': wave0['moves'],
            'drained_after': sim['drained'],
            'blocker': wave0['blocker'],
        },
        'submission_findings': submit_findings,
        'multi_wave_guard': multi_wave,
        'greedy_assignment_validation': assignment_errors,
        'scale': {'nodes': len(parsed.data['nodes']),
                  'moving_pods': len(solver.moving),
                  'all_pods': len(parsed.data['pods']),
                  'volumes': len(parsed.data['volumes'])},
    }


def _expectation_met(verdict, expect, expect_greedy, exhaustive_status):
    if expect is not None and expect != exhaustive_status:
        return False
    if expect_greedy == 'blocked' and verdict not in (VERDICT_STRATEGY_MISS, VERDICT_SUBMIT_ERROR):
        return False
    if expect_greedy == 'completed' and verdict != VERDICT_AGREE_FEASIBLE:
        return False
    return True


def _submission_findings(sim, wave0, baseline_inventory, snapshot):
    """失败波次不得留下半波动作，不得污染 drained，后续波必须 skipped。"""
    findings = []
    if wave0['status'] == 'blocked':
        if wave0['moves']:
            findings.append(f"阻断波仍记录了 {len(wave0['moves'])} 个半波动作")
        if sim['drained']:
            findings.append(f"阻断后 drained 未回滚: {sim['drained']}")
        later = [w for w in sim['waves'][1:] if w.get('status') != 'skipped']
        if later:
            findings.append('阻断后的后续波未标记 skipped')
        # 阻断后逐节点 Pod 清单必须与输入基线完全一致，证明无半波落位残留。
        drifted = {node: {'before': baseline_inventory.get(node, []), 'after': after}
                   for node, after in inventory_after(snapshot, sim).items()
                   if after != baseline_inventory.get(node, [])}
        if drifted:
            findings.append(f'阻断后 Pod 落点相对输入基线发生漂移: {drifted}')
    return findings


def _multi_wave_guard(parsed, targets, pressure):
    """构造一个第二波，确认第一波阻断后第二波被整体跳过、没有任何动作。

    第二波目标取一个与第一波不同的可调度节点；若没有可用节点则跳过本核对。
    """
    target_set = set(targets)
    followup = [node['name'] for node in parsed['nodes']
                if node['name'] not in target_set and node['schedulable']]
    if not followup:
        return {'findings': [], 'second_wave_status': 'not_applicable'}
    waves = [{'nodes': list(targets), 'wait': 0},
             {'nodes': [followup[0]], 'wait': 1}]
    sim = run_production_rehearsal(parsed, waves, pressure)
    first, second = sim['waves']
    findings = []
    if first['status'] == 'blocked':
        if second['status'] != 'skipped':
            findings.append(f"第一波阻断后第二波状态为 {second['status']}，应为 skipped")
        if second.get('moves'):
            findings.append('第一波阻断后第二波仍产生动作，存在半波/越波提交')
        if sim['drained']:
            findings.append(f"多波阻断后 drained 未回滚: {sim['drained']}")
    return {'findings': findings, 'second_wave_status': second['status']}


def run_fixture(path):
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    meta, snapshot = raw['case'], deepcopy(raw['snapshot'])
    records = [run_case(meta['id'], snapshot, raw['wave']['nodes'], raw.get('pressure', {}),
                        expect=meta.get('expect'), expect_greedy=meta.get('expect_greedy'),
                        note=meta.get('why', ''))]
    alteration = meta.get('alteration')
    if alteration:
        patched = _apply_patch(deepcopy(raw['snapshot']), alteration['patch'])
        records.append(run_case(
            alteration['id'], patched, raw['wave']['nodes'], raw.get('pressure', {}),
            expect=alteration.get('expect'),
            note=f"对照: {alteration.get('title', '')} | 原案例 {meta['id']}"))
    return records


def run_fuzz(count):
    records = []
    for seed in range(count):
        snapshot, targets, pressure = fuzzgen.build_instance(seed)
        record = run_case(f'fuzz-{seed:04d}', snapshot, targets, pressure,
                          fuzz_seed=seed, node_limit=FUZZ_NODE_LIMIT)
        records.append(record)
    return records


def http_submission_guard():
    """至少一次经真实 HTTP 生产试算入口验证：失败时档案里没有半波。"""
    import tempfile
    from threading import Thread
    from urllib.request import Request, urlopen
    from perchcape.http import server
    from perchcape.api import API, PREFIX

    fixture = ROOT / 'verification' / 'fixtures' / 'B01_greedy_miss.json'
    raw = json.loads(fixture.read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='perchcape-verify-') as directory:
        app = server('127.0.0.1', 0, API(Archive(Store(directory))))
        thread = Thread(target=app.serve_forever)
        thread.start()
        try:
            url = f'http://127.0.0.1:{app.server_port}{PREFIX}'
            def post(route, payload):
                req = Request(url + route, data=json.dumps(payload).encode(),
                              headers={'Content-Type': 'application/json'})
                with urlopen(req, timeout=5) as resp:
                    return json.load(resp)
            snap = post('snapshots', raw['snapshot'])
            plan = {'snapshot': snap['id'],
                    'waves': [raw['wave']], 'pressure': raw.get('pressure', {})}
            rehearsal_record = post('rehearsals', plan)
            # 重新用 GET 读取档案，确认落盘内容与响应一致。
            rid = rehearsal_record['id']
            with urlopen(Request(f'{url}rehearsals/{rid}'), timeout=5) as resp:
                stored = json.load(resp)
            with urlopen(Request(f'{url}rehearsals'), timeout=5) as resp:
                listing = json.load(resp)
            wave = stored['result']['waves'][0]
            findings = []
            if rid not in listing.get('ids', []):
                findings.append('失败试算未进入档案摘要列表')
            if wave['status'] != 'blocked' or wave['moves']:
                findings.append('HTTP 档案中的失败波出现动作或状态错误')
            if stored['result']['drained']:
                findings.append('HTTP 档案 drained 未回滚')
            return {
                'entry': 'HTTP POST /api/perchcape/rehearsals',
                'fixture': raw['case']['id'],
                'rehearsal_id': rid,
                'wave_status': wave['status'],
                'blocker': wave['blocker'],
                'moves_in_archived_wave': wave['moves'],
                'drained_in_archive': stored['result']['drained'],
                'findings': findings,
                'clean': not findings,
            }
        finally:
            app.shutdown()
            thread.join()


def summarize(records, http_guard):
    buckets = {}
    for record in records:
        buckets.setdefault(record['verdict'], []).append(record['label'])
    expectation_failures = [r['label'] for r in records if not r['expectation_met']]
    submit_errors = [r['label'] for r in records if r['verdict'] == VERDICT_SUBMIT_ERROR]
    return {
        'total_cases': len(records),
        'by_verdict': {key: sorted(values) for key, values in sorted(buckets.items())},
        'counts': {key: len(values) for key, values in sorted(buckets.items())},
        'expectation_failures': expectation_failures,
        'submit_errors': submit_errors,
        'http_submission_guard_clean': http_guard['clean'],
    }


def render_markdown(report):
    lines = ['# 栖岬整波落位独立校验报告', '',
             f"- 规则版本: `{report['ruleset']}`",
             f"- Python: {report['python']}",
             f"- 生成时间(UTC): {report['generated_utc']}",
             f"- 案例总数: {report['summary']['total_cases']}", '']
    title = {
        VERDICT_INPUT_BLOCKED: '输入必然受阻（穷举证明无解，贪心同样失败）',
        VERDICT_STRATEGY_MISS: '策略遗漏（穷举可行，生产贪心误报无解）',
        VERDICT_SUBMIT_ERROR: '提交状态错误',
        VERDICT_AGREE_FEASIBLE: '可行且策略一致（贪心落位已独立复核合法）',
        VERDICT_AGREE_INFEASIBLE: '无解且结论一致（模糊实例）',
        VERDICT_INDETERMINATE: '搜索截断，独立证据无法定论（不计入可行/无解）',
    }
    lines.append('## 结论分类')
    for key, names in report['summary']['by_verdict'].items():
        lines.append(f"- **{title.get(key, key)}** ({len(names)}): {', '.join(names)}")
    lines.append('')
    lines.append('## 手写案例与对照细节')
    for record in report['records']:
        if record['fuzz_seed'] is not None:
            continue
        ex, pg = record['exhaustive'], record['production_greedy']
        lines.extend([
            f"### {record['label']} — {record['verdict']}",
            f"- 规模: 节点 {record['scale']['nodes']}，待迁 Pod {record['scale']['moving_pods']}，"
            f"卷 {record['scale']['volumes']}",
            f"- 穷举: `{ex['status']}`，搜索节点 {ex['stats']['nodes_visited']}、"
            f"回溯 {ex['stats']['backtracks']}，每个 Pod 都有候选: {ex['every_pod_has_candidate']}",
            f"- 生产贪心: blocked={pg['blocked']}，code={pg['blocker_code']}，"
            f"阻断 Pod={pg['blocked_pod']}，半尝试={len(pg['attempted'])}",
            f"- 生产试算: 波状态={record['production_rehearsal']['wave_status']}，"
            f"drained={record['production_rehearsal']['drained_after']}，"
            f"提交问题={record['submission_findings'] or '无'}",
            f"- 多波核对: 第二波={record['multi_wave_guard']['second_wave_status']}，"
            f"问题={record['multi_wave_guard']['findings'] or '无'}",
        ])
        if ex['assignment']:
            lines.append(f"- 穷举找到的整波落位: `{json.dumps(ex['assignment'], ensure_ascii=False)}`")
        lines.append(f"- 说明: {record['note']}")
        lines.append('')
    fuzz = [r for r in report['records'] if r['fuzz_seed'] is not None]
    if fuzz:
        miss = [r['label'] for r in fuzz if r['verdict'] == VERDICT_STRATEGY_MISS]
        infeas = [r['label'] for r in fuzz if r['verdict'] in
                  (VERDICT_INPUT_BLOCKED, VERDICT_AGREE_INFEASIBLE)]
        feasible = [r['label'] for r in fuzz if r['verdict'] == VERDICT_AGREE_FEASIBLE]
        unknown = [r['label'] for r in fuzz if r['verdict'] == VERDICT_INDETERMINATE]
        lines.extend([
            '## 确定性模糊扫描覆盖',
            f"- 实例数: {len(fuzz)}（固定种子 0..{len(fuzz) - 1}，可重复）",
            f"- 规模范围: 节点 3–7，待迁托管 Pod 2–8，随机 CPU/内存/槽位/卷区/选择器/污点/压力预留",
            f"- 确定可行且一致: {len(feasible)}；贪心遗漏: {len(miss)} {miss[:10]}",
            f"- 穷举判定无解: {len(infeas)}",
            f"- 搜索截断(达到 {FUZZ_NODE_LIMIT} 节点上限，结论存疑): {len(unknown)} {unknown[:10]}",
            '',
        ])
    guard = report['http_guard']
    lines.extend([
        '## 生产试算入口的半波提交核对（真实 HTTP）',
        f"- 入口: `{guard['entry']}`，案例 `{guard['fixture']}`",
        f"- 档案 ID: `{guard['rehearsal_id']}`",
        f"- 失败波状态: `{guard['wave_status']}`，阻断原因: `{guard['blocker']['code']}`",
        f"- 档案内该波动作数: {len(guard['moves_in_archived_wave'])}，"
        f"drained: {guard['drained_in_archive']}",
        f"- 结论: {'干净，未提交半波' if guard['clean'] else '发现提交问题: ' + str(guard['findings'])}",
        '',
        '## 独立证据覆盖边界',
        '- 穷举器独立重写全部硬约束（关闭节点、node_selector、污点、卷区、CPU/内存/槽位），'
        '不导入生产放置代码；完整枚举给出 feasible/infeasible 确定结论。',
        '- 手写案例覆盖：资源形状必然无解、卷区必然无解、卷区驱动的贪心遗漏、'
        '纯资源碎片贪心遗漏、宽裕可行基线，以及放宽资源/卷区后结论翻转的对照。',
        '- 模糊实例覆盖 3–7 节点、2–8 待迁 Pod 的随机形状与压力条件，规模上界由搜索节点数统计明示。',
    ])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description='栖岬整波落位独立校验器')
    parser.add_argument('--fixtures', default=str(Path(__file__).parent / 'fixtures'))
    parser.add_argument('--reports', default=str(Path(__file__).parent / 'reports'))
    parser.add_argument('--fuzz', type=int, default=80)
    args = parser.parse_args()

    records = []
    for path in sorted(Path(args.fixtures).glob('*.json')):
        records.extend(run_fixture(path))
    records.extend(run_fuzz(args.fuzz))

    http_guard = http_submission_guard()
    report = {
        'ruleset': RULESET,
        'python': platform.python_version(),
        'generated_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'fuzz_node_limit': FUZZ_NODE_LIMIT,
        'summary': summarize(records, http_guard),
        'http_guard': http_guard,
        'records': records,
    }
    report_dir = Path(args.reports)
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    json_path = report_dir / f'verification-{stamp}.json'
    md_path = report_dir / f'verification-{stamp}.md'
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    md_path.write_text(render_markdown(report), encoding='utf-8')
    (report_dir / 'latest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                            encoding='utf-8')
    (report_dir / 'latest.md').write_text(render_markdown(report), encoding='utf-8')

    summary = report['summary']
    print(json.dumps({'total': summary['total_cases'], 'counts': summary['counts'],
                      'expectation_failures': summary['expectation_failures'],
                      'submit_errors': summary['submit_errors'],
                      'http_guard_clean': http_guard['clean'],
                      'json_report': str(json_path), 'md_report': str(md_path)},
                     ensure_ascii=False, indent=2))
    failed = bool(summary['expectation_failures'] or summary['submit_errors']
                  or not http_guard['clean'])
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
