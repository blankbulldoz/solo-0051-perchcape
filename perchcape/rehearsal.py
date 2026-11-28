from . import RULESET, scenario, storage
from .availability import check
from .state import State
from .timeline import pending
from .wave import rehearse


def _restore_state(state, token):
    minute, replicas, drained = token
    state.minute = minute
    state.replicas = replicas
    state.drained = set(drained)


def simulate(snapshot, plan, stress):
    waves = plan['waves']
    window = plan.get('window')
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    storage_state = storage.StorageState.from_snapshot(snapshot)
    results = []
    blocked = False
    storage_active = storage_state.active
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            candidate, result, rollback = rehearse(snapshot, state, wave, reserves, storage_state)
            if result['status'] == 'completed' and window is not None:
                wave_finish = max((move['ready_at'] for move in result['moves']),
                                  default=state.minute)
                if state.minute > window or wave_finish > window:
                    result['status'] = 'blocked'
                    result['blocker'] = dict(code='window_exceeded', window=window,
                                             minute=state.minute, finish_minute=wave_finish)
                    # 超窗波整波撤销：不保留拟议动作与存储证据。
                    result['moves'] = []
                    for key in ('waits', 'storage_events', 'exclusive_waits', 'pending'):
                        result.pop(key, None)
                    _restore_state(state, rollback['state'])
                    if storage_active and rollback['storage'] is not None:
                        storage_state.restore(rollback['storage'])
                else:
                    state = candidate
            elif result['status'] == 'completed':
                state = candidate
            blocked = result['status'] == 'blocked'
        results.append({'index': index} | result)
    payload = dict(ruleset=RULESET, status='blocked' if blocked else 'completed', waves=results,
                   drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                   availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
    if storage_active or window is not None:
        payload['window'] = window
        ready_at = [replica.ready_at for replica in state.replicas.values()
                    if replica.ready_at is not None and replica.node not in state.offline]
        payload['finish_minute'] = max(ready_at, default=state.minute)
        payload['within_window'] = (window is None or payload['finish_minute'] <= window)
        if window is not None and blocked:
            payload['within_window'] = False
    return payload
