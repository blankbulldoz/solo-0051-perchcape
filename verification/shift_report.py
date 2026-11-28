"""生成“调整替身回暖分钟 / 维护窗口端点后哪些波移位或失去区间”的报告。

读取 examples/estuary.json（受信仓库自带输入），构造带窗口的基线方案，
分别修改工作负载 warmup 与窗口 open/close，输出 Markdown 与 JSON 两份报告。
运行：python3 -I verification/shift_report.py
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from perchcape import report as report_module
from perchcape.archive import Archive
from perchcape.snapshot import read as read_snapshot
from perchcape.store import Store
import tempfile


def load_snapshot():
    raw = json.loads((ROOT / 'examples' / 'estuary.json').read_bytes())
    return read_snapshot(raw)


def base_plan():
    # gull-ink 在 00:00 窗口内开工；gull-sand 的窗口 00:04 才打开，且 00:06 关闭。
    return dict(
        schedule=dict(origin='00:00', windows=[
            dict(name='ink-window', nodes=['gull-ink'], open='00:00', close='00:08'),
            dict(name='sand-window', nodes=['gull-sand'], open='00:04', close='00:06'),
        ]),
        waves=[dict(nodes=['gull-ink'], wait=0),
               dict(nodes=['gull-sand'], wait=4)],
    )


def with_warmup(snapshot_data, workload_name, warmup):
    changed = copy.deepcopy(snapshot_data)
    for workload in changed['workloads']:
        if workload['name'] == workload_name:
            workload['warmup'] = warmup
    return changed


def with_window_endpoint(plan, window_name, **endpoints):
    changed = copy.deepcopy(plan)
    for window in changed['schedule']['windows']:
        if window['name'] == window_name:
            window.update(endpoints)
    return changed


def main():
    snapshot = load_snapshot()
    stress = dict(offline=[], reserves={})
    baseline = base_plan()

    scenarios = []

    # 调整 A：把 beacon 回暖由 4 分钟拉长到 6 分钟。
    slower = read_snapshot(with_warmup(snapshot.data, 'beacon', 6))
    scenarios.append(('warmup-beacon-4-to-6', snapshot, slower, baseline, baseline))

    # 调整 B：把 sand 窗口闭合点由 00:06 提前到 00:05，区间缩成 [00:04,00:05)，
    # 第 4 分钟仍可开工，但留给后续动作的可执行区间被压缩。
    tight = with_window_endpoint(baseline, 'sand-window', close='00:05')
    scenarios.append(('sand-window-close-0006-to-0005', snapshot, snapshot, baseline, tight))

    # 调整 C：把 sand 窗口打开点由 00:04 推迟到 00:05。
    later = with_window_endpoint(baseline, 'sand-window', open='00:05')
    scenarios.append(('sand-window-open-0004-to-0005', snapshot, snapshot, baseline, later))

    out_dir = ROOT / 'verification' / 'output'
    out_dir.mkdir(exist_ok=True)
    summaries = []
    with tempfile.TemporaryDirectory(prefix='perchcape-report-') as directory:
        archive = Archive(Store(directory))
        for name, base_snap, changed_snap, base_plan_value, changed_plan in scenarios:
            # 基线与调整方案各自冻结对应快照（warmup 变化会改变快照身份）。
            base_key = archive.freeze(base_snap.data)['id']
            changed_key = archive.freeze(changed_snap.data)['id']
            parsed_base = _parsed(archive, base_key, base_plan_value)
            parsed_changed = _parsed(archive, changed_key, changed_plan)
            comparison = report_module.compare_runs(
                base_snap, changed_snap, parsed_base, parsed_changed, stress)
            markdown = report_module.markdown(comparison)
            (out_dir / f'{name}.md').write_text(markdown, encoding='utf-8')
            (out_dir / f'{name}.json').write_text(
                json.dumps(comparison, ensure_ascii=False, indent=2), encoding='utf-8')
            summaries.append((name, comparison))

    for name, comparison in summaries:
        print(f'== {name} ==')
        for row in comparison['waves']:
            for effect in row['effects']:
                print(f"  波{row['index']} {effect['kind']}: {effect['detail']}")
        print()
    print(f'报告已写入 {out_dir}')


def _parsed(archive, key, plan):
    from perchcape import scenario
    return scenario.read(plan, archive.input(key))


if __name__ == '__main__':
    main()
