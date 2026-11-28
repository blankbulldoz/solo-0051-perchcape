"""单区故障接管证明：在维护方案的离散时点逐区试算故障结论。"""
from copy import copy
from dataclasses import replace

from . import RULESET
from .availability import check
from .budget_policy import matches
from .candidates import evaluate
from .capacity import NodeCapacity
from .errors import InputError
from .fields import texts
from .identity import scoped
from .placement import assign
from .state import State
from .timeline import pending
from .wave import rehearse

PHASES = ('before_eviction', 'warmup')
SCOPE_NOTE = '证明仅覆盖列出的离散时点，时点之间的窗口与未演练的稳态不在保证范围内'


def selected(raw, snapshot):
    known = {scoped(budget) for budget in snapshot.data['budgets']}
    value = raw.get('services')
    if value is None:
        return sorted(known)
    names = texts(value, '关心的服务')
    if not names:
        raise InputError('关心的服务至少需要一个预算')
    unknown = set(names) - known
    if unknown:
        raise InputError(f'涉及未知预算 {", ".join(sorted(unknown))}')
    return names


def freeze(state):
    return State(dict(state.replicas), set(state.offline), set(state.drained), state.minute)


def prove(snapshot, waves, services):
    budgets = [budget for budget in snapshot.data['budgets'] if scoped(budget) in services]
    workloads = snapshot.by('workloads')
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    pods = {scoped(pod): pod for pod in snapshot.data['pods']}
    owners = {key: f'{pod["namespace"]}/{pod["owner"]}' for key, pod in pods.items() if pod['owner']}
    zones = {}
    for node in snapshot.data['nodes']:
        zones.setdefault(node['zone'], []).append(node['name'])
    zones = {zone: sorted(names) for zone, names in sorted(zones.items())}

    def concerns(key):
        return any(matches(budget, pods[key]) for budget in budgets)

    def outcome(state, zone, names):
        failed = replace(state, offline=state.offline | set(names))
        rows = [dict(budget=row['budget'], desired=row['desired'], minimum=row['minimum'],
                     ready=row['ready'], holds=row['ready'] >= row['minimum'])
                for row in check(budgets, workloads, failed, ())]
        lost = sorted(key for key, replica in state.replicas.items()
                      if state.is_ready(replica) and replica.node in names)
        pending_lost = sorted(key for key, replica in state.replicas.items()
                              if replica.ready_at is not None and state.minute < replica.ready_at
                              and replica.node in names)
        displaced = {key: replica for key, replica in state.replicas.items()
                     if replica.node in names and replica.pod['mode'] == 'managed'}
        branch = replace(failed, replicas=copy(failed.replicas))
        for key in displaced:
            del branch.replicas[key]
        capacity = NodeCapacity(nodes, branch.replicas.values(), {})
        stranded = sorted(key for key, replica in displaced.items()
                          if not any(evaluate(replica.pod, node, branch, volumes, capacity)['eligible']
                                     for node in nodes.values()))
        placed, blocker = assign(snapshot, branch, displaced, {})
        stranded = [key for key in stranded if concerns(key)]
        blocked = blocker is not None and concerns(blocker['pod'])
        holds = all(row['holds'] for row in rows) and not stranded and not blocked
        return dict(zone=zone, nodes=names, holds=holds, budgets=rows, lost=lost,
                    pending_lost=pending_lost, displaced=sorted(displaced), stranded=stranded,
                    placed=placed, blocker=blocker if blocked else None,
                    recover_at=max((move['ready_at'] for move in placed), default=None)
                    if blocker is None else None)

    state = State.from_snapshot(snapshot, ())
    probes = []
    counterexamples = []
    gaps = []
    blocked_at = None
    for index, wave in enumerate(waves, start=1):
        if blocked_at is not None:
            continue
        observed = {}

        def watch(phase, seen):
            observed[phase] = freeze(seen)

        state, result = rehearse(snapshot, state, wave, {}, watch)
        for phase in PHASES:
            seen = observed.get(phase)
            if seen is None:
                continue
            outcomes = [outcome(seen, zone, names) for zone, names in zones.items()]
            probes.append(dict(wave=index, phase=phase, minute=seen.minute, nodes=wave['nodes'],
                               wave_status=result['status'], zones=outcomes))
            for item in outcomes:
                if item['holds']:
                    continue
                violating = [row for row in item['budgets'] if not row['holds']]
                affected = {row['budget'] for row in violating}
                affected.update(owners[key] for key in item['stranded'])
                if item['blocker'] is not None:
                    affected.add(owners[item['blocker']['pod']])
                counterexamples.append(dict(
                    wave=index, phase=phase, minute=seen.minute, zone=item['zone'], nodes=item['nodes'],
                    services=sorted(affected), budgets=violating, lost=item['lost'],
                    pending_lost=item['pending_lost'], stranded=item['stranded'], blocker=item['blocker'],
                    replay=dict(snapshot=snapshot.id, waves=waves, pressure=dict(offline=item['nodes']))))
        if result['status'] == 'blocked':
            blocked_at = index
            gaps.append(f'第 {index} 波受阻（{result["blocker"]["code"]}），后续波次未执行，对应时点未纳入证明范围')
    last = max((probe['minute'] for probe in probes), default=0)
    late = [event for event in pending(state) if event['minute'] > last]
    if late:
        horizon = max(event['minute'] for event in late)
        gaps.append(f'替身回暖持续至第 {horizon} 分钟，晚于最后探测时点第 {last} 分钟，回暖完成后的稳态未纳入证明范围')
    scope = dict(waves=len(waves), probed=len(probes),
                 minutes=sorted({probe['minute'] for probe in probes}), zones=sorted(zones),
                 services=services, complete=not gaps, gaps=gaps, note=SCOPE_NOTE)
    return dict(ruleset=RULESET, status='refuted' if counterexamples else 'proven',
                probes=probes, counterexamples=counterexamples, scope=scope)
