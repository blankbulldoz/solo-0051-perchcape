from . import RULESET, scenario
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def simulate(snapshot, waves, stress):
    state = State.from_snapshot(snapshot, stress['offline'])
    ledger = scenario.ledger(stress)
    # 存在时间窗口承诺时承诺台账接管节点余量；否则保留原静态单次预留输入与遍历。
    reserves = None if ledger.commitments else scenario.reservations(stress)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(snapshot, state, wave, reserves, ledger)
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
