from . import RULESET, scenario
from .availability import check
from .observations import ObservationLog
from .state import State
from .timeline import pending
from .wave import rehearse


def segment(snapshot, waves, stress, observations=(), state=None, start=1, upto=None):
    """从给定状态起模拟 waves[start-1:upto]，返回 (状态, 波次记录, 观察台账)。

    接续段的第一波从 max(接续时刻, 上波分钟 + 方案等待) 开始：接续时刻取父段
    结束分钟与最晚观察分钟的较大者，方案等待已被现实时间覆盖的部分不重复计时。
    没有实际执行波次的段（仅用于重算父链前缀）不推进时钟。
    """
    state = state or State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    log = ObservationLog(observations)
    prefix_minute = state.minute
    rows = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if index < start or (upto is not None and index > upto):
            continue
        if blocked:
            row = {'index': index} | wave | {'status': 'skipped', 'minute': None}
        else:
            if index == start:
                latest = max((entry['minute'] for entry in observations), default=prefix_minute)
                state.minute = max(prefix_minute, latest)
                delay = max(0, prefix_minute + wave['wait'] - state.minute)
            else:
                delay = wave['wait']
            state, facts = rehearse(snapshot, state, wave, reserves, log, delay)
            row = {'index': index} | facts
            blocked = facts['status'] == 'blocked'
        rows.append(row)
    return state, rows, log


def simulate(snapshot, waves, stress, observations=(), state=None, start=1, inherited=()):
    state, rows, log = segment(snapshot, waves, stress, observations, state, start)
    results = [row | {'inherited': True} for row in inherited] + rows
    blocked = any(row['status'] == 'blocked' for row in rows)
    result = dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                  drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                  availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
    if observations or inherited:
        result.update(observations=log.report, inherited=len(inherited))
    return result
