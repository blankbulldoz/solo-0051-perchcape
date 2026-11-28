from . import clock
from .availability import check
from .placement import assign
from .timeline import advance, pending

# 窗口受限时只在有限时轴上预计算可开工区间，避免无限推演。
HORIZON_MINUTES = 2 * clock.DAY_MINUTES
OPEN_ENDED = '不受窗口限制'


def workable_interval(state, nodes, start):
    """从 start 起算、目标节点全部处于打开窗口的最早可开工区间 [from, to)。

    没有任何窗口约束时区间右端开放（不受窗口限制）；此刻不可开工时 from 为
    下一次共同打开的分钟，to 取各约束窗口最早的闭合分钟。
    """
    constraints = []
    seen = set()
    for node in nodes:
        for window in state.windows_for(node):
            if window['name'] not in seen:
                seen.add(window['name'])
                constraints.append(window)
    if not constraints:
        return dict(from_minute=start, to_minute=None,
                    from_clock=state.wall_clock(start), to_clock=OPEN_ENDED,
                    windows=[], constrained=False)
    horizon = start + HORIZON_MINUTES
    openings = {window['name']: clock.next_open(window, start) for window in constraints}
    common_open = max(openings.values())
    rows = []
    closes = []
    for node in nodes:
        for window in state.windows_for(node):
            is_open = clock.is_open(window, common_open)
            if is_open:
                closes.append(clock.next_close(window, common_open))
            rows.append(dict(node=node, window=window['name'], open=window['open'], close=window['close'],
                             open_clock=state.wall_clock(clock.interval_start(window, common_open)),
                             close_clock=state.wall_clock(clock.next_close(window, common_open)),
                             is_open=is_open))
    earliest_close = min(closes) if closes else common_open
    end = min(earliest_close, horizon)
    return dict(from_minute=common_open, to_minute=end,
                from_clock=state.wall_clock(common_open), to_clock=state.wall_clock(end),
                windows=sorted(rows, key=lambda row: (row['node'], row['window'])), constrained=True)


def rehearse(snapshot, state, wave, reserves, start):
    targets = set(wave['nodes'])
    delay = max(0, start - state.minute)
    # 同一分钟的显式顺序：先推进时轴让 ready_at <= start 的替身按半开约定回暖，
    # 再用窗口的半开区间判定能否开工，最后才核对预算。两个判定都落在 start 这一分钟，
    # 因此“窗口在 t 关闭/打开”和“替身在 t 就绪”的先后由本顺序唯一确定。
    recovery = advance(state, delay)
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], start_at=wave['start_at'],
                 minute=state.minute, clock=state.wall_clock(), recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None,
                 open_windows=state.open_windows())
    interval = workable_interval(state, targets, state.minute)
    facts['workable'] = interval
    offline = targets & state.offline
    if offline:
        return state, facts | dict(status='blocked', blocker=dict(code='target_offline', nodes=sorted(offline)))
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned))
    # 窗口闸门：边界由半开区间 [open, close) 的明确约定决定。
    closed = state.closed_windows(targets)
    if closed:
        return state, facts | dict(status='blocked',
                                   blocker=dict(code='maintenance_window', closed=closed,
                                                next_workable=interval))
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed))
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves)
    if blocker:
        return state, facts | dict(status='blocked', blocker=blocker)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))
