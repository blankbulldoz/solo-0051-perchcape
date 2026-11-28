"""对比基线与调整后的预演，解释哪些波次随替身回暖或窗口端点调整而移位。

报告只消费生产层归档结果（同一份规范化快照与规则集），不重新实现时轴逻辑，
因此结论与档案证据天然一致。
"""
from . import clock
from . import rehearsal as rehearsal_module


def _clock(state_origin, minute):
    return clock.format_clock(state_origin + minute)


def compare_runs(baseline_snapshot, adjusted_snapshot, baseline_plan, adjusted_plan, stress):
    """复算两份方案并逐波给出移位、窗口与可执行区间差异。

    两份方案可以基于不同快照（例如 warmup 调整），因此分别接收基线与调整后快照。
    """
    base = rehearsal_module.simulate(baseline_snapshot, baseline_plan, stress)
    changed = rehearsal_module.simulate(adjusted_snapshot, adjusted_plan, stress)
    origin = baseline_plan['origin']
    rows = []
    for index, (wave_base, wave_changed) in enumerate(zip(base['waves'], changed['waves']), start=1):
        entry = dict(index=index, nodes=wave_base['nodes'],
                     baseline=_wave_view(origin, wave_base),
                     adjusted=_wave_view(origin, wave_changed),
                     effects=[])
        _explain(entry, wave_base, wave_changed)
        rows.append(entry)
    extra = max(len(base['waves']), len(changed['waves']))
    return dict(schedule=dict(baseline=_schedule_view(baseline_plan), adjusted=_schedule_view(adjusted_plan)),
                waves=rows, wave_count=extra,
                baseline_status=base['status'], adjusted_status=changed['status'])


def _wave_view(origin, wave):
    if wave['status'] == 'skipped':
        return dict(status='skipped', minute=None, clock=None,
                    workable_from=None, workable_to=None, blocker=None)
    interval = wave['workable']
    return dict(status=wave['status'], minute=wave['minute'],
                clock=_clock(origin, wave['minute']),
                workable_from=interval['from_clock'], workable_to=interval['to_clock'],
                blocker=wave['blocker']['code'] if wave['blocker'] else None)


def _schedule_view(plan):
    return [dict(name=window['name'], nodes=window['nodes'],
                 open=clock.format_clock(plan['origin'] + window['open']),
                 close=clock.format_clock(plan['origin'] + window['close']))
            for window in plan['windows']]


def _explain(entry, before, after):
    effects = entry['effects']
    if before['minute'] != after['minute'] and after['minute'] is not None and before['minute'] is not None:
        delta = after['minute'] - before['minute']
        effects.append(dict(kind='shifted',
                            detail=f"开工由 {before['clock']} 移到 {after['clock']}（{delta:+d} 分钟）"))
    if before['status'] == 'completed' and after['status'] == 'blocked':
        effects.append(dict(kind='lost_interval',
                            detail=f"波次失去可执行区间：{after['blocker']['code']}"))
        if after['blocker'].get('next_workable'):
            nxt = after['blocker']['next_workable']
            effects.append(dict(kind='next_window',
                                detail=f"下一个共同可开工区间 {nxt['from_clock']} – {nxt['to_clock']}"))
    if before['status'] == 'blocked' and after['status'] == 'completed':
        effects.append(dict(kind='regained_interval', detail='调整后重新获得可执行区间'))
    if (before['status'] != 'skipped' and after['status'] != 'skipped'
            and before.get('workable') != after.get('workable')):
        b, a = before['workable'], after['workable']
        if (b['from_clock'], b['to_clock']) != (a['from_clock'], a['to_clock']):
            effects.append(dict(kind='window_moved',
                                detail=f"可开工区间由 {b['from_clock']}–{b['to_clock']} 变为 {a['from_clock']}–{a['to_clock']}"))
    # 阻断向下游传播：基线能跑而调整后出现 skipped。
    if before['status'] != 'skipped' and after['status'] == 'skipped':
        effects.append(dict(kind='cascade_skipped', detail='前序波次阻断，本波未执行'))
    if not effects:
        effects.append(dict(kind='unchanged', detail='开工时刻、状态与可开工区间均无变化'))


def markdown(report):
    """把对比结果渲染为值班交接可读的 Markdown 报告。"""
    lines = ['# 波次移位与可执行区间报告', '',
             f"- 基线结论：{report['baseline_status']}；调整后结论：{report['adjusted_status']}",
             f"- 基线窗口：{_format_schedule(report['schedule']['baseline'])}",
             f"- 调整窗口：{_format_schedule(report['schedule']['adjusted'])}", '']
    for row in report['waves']:
        b, a = row['baseline'], row['adjusted']
        lines.append(f"## 第 {row['index']} 波 · {'、'.join(row['nodes'])}")
        lines.append(f"- 基线：{b['status']} @ {b['clock'] or '—'}，区间 {b['workable_from']}–{b['workable_to']}"
                     if b['clock'] else f"- 基线：{b['status']}")
        if a['clock']:
            lines.append(f"- 调整：{a['status']} @ {a['clock']}，区间 {a['workable_from']}–{a['workable_to']}"
                         + (f"（阻断 {a['blocker']}）" if a['blocker'] else ''))
        else:
            lines.append(f"- 调整：{a['status']}")
        for effect in row['effects']:
            lines.append(f"- {effect['detail']}")
        lines.append('')
    return '\n'.join(lines)


def _format_schedule(windows):
    if not windows:
        return '无窗口约束（相对分钟时轴）'
    return '；'.join(f"{w['name']}[{w['open']},{w['close']})→{'、'.join(w['nodes'])}" for w in windows)
