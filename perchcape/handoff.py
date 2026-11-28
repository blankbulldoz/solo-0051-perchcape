"""服务操作视图与重试分类。

波次视角按节点归集证据，交接时值班人按服务点名。本模块不重新试算，只把已归档
预演的波次事实重组为按工作负载（服务）归集的操作视图，使两个视角引用同一批
动作与证据。重试分类只比较方案输入，便于分清改等待、换目标与仅换查看顺序。
"""
from .budget_policy import matches
from .candidates import evaluate
from .capacity import NodeCapacity
from .errors import InputError
from .fields import obj
from .identity import scoped
from .scenario import read as read_plan, reservations
from .state import State

WAIT_CHANGED = 'wait_changed'
TARGET_CHANGED = 'target_changed'
VIEW_ONLY = 'view_only'

RETRY_KIND = {
    WAIT_CHANGED: '调整等待',
    TARGET_CHANGED: '更换目标',
    VIEW_ONLY: '仅换查看顺序',
}

DISPOSITION = {
    'wait_recovery': '先等回暖恢复',
    'change_target': '仍须更换节点落点',
    'no_risk': '本预演未受影响',
}


def _owner_key(pod):
    return f'{pod["namespace"]}/{pod["owner"]}'


def _service_pods(snapshot):
    owners = {}
    for pod in snapshot.data['pods']:
        if pod['mode'] == 'managed':
            owners.setdefault(_owner_key(pod), []).append(scoped(pod))
    return {key: sorted(pods) for key, pods in owners.items()}


def _budget_owner_count(snapshot, budget):
    """预算选择器覆盖到的服务数量；多于一个即重叠预算。"""
    owners = {_owner_key(pod) for pod in snapshot.data['pods']
              if pod['mode'] == 'managed' and matches(budget, pod)}
    return len(owners)


def _service_events(result, members):
    """把同一档案里的波次事实按服务拆开，动作与证据均沿用原波次记录。"""
    waves = []
    for wave in result['waves']:
        moves = [move for move in wave.get('moves', []) if move['pod'] in members]
        retained = [pod for pod in wave.get('retained', []) if pod in members]
        recovered = [event for event in wave.get('recovered', []) if event['pod'] in members]
        budgets = [row for row in wave.get('budgets', [])
                   if members.intersection(row['affected']) or members.intersection(row['lost'])]
        if not (moves or retained or recovered or budgets or wave.get('blocker')):
            continue
        blocker = None
        if wave.get('blocker') and wave['blocker'].get('code') == 'budget':
            names = set(wave['blocker'].get('budgets', ()))
            touched = {row['budget'] for row in budgets if not row['allowed']}
            shared = sorted(names & touched)
            if shared:
                blocker = dict(code='budget', budgets=shared)
        waves.append(dict(index=wave['index'], status=wave['status'], nodes=list(wave['nodes']),
                          minute=wave['minute'], wait=wave['wait'], moves=moves,
                          retained=retained, recovered=recovered, budgets=budgets, blocker=blocker))
    return waves


def _first_risk(waves):
    """首个真实风险：最早出现就绪副本损失且被预算拒绝的波次，否则取首个阻断波。"""
    for wave in waves:
        denied = [row['budget'] for row in wave['budgets'] if not row['allowed'] and row['lost']]
        if denied:
            return dict(wave=wave['index'], minute=wave['minute'],
                        code='budget', budgets=sorted(denied))
    for wave in waves:
        if wave['blocker']:
            return dict(wave=wave['index'], minute=wave['minute'],
                        code=wave['blocker']['code'], budgets=wave['blocker'].get('budgets', []))
    return None


def _warming_ledger(waves, members):
    """逐波记录仍在暖机的副本：来自先前波次替身、截至该波开始尚未就绪。"""
    ready_at = {}
    recovered = set()
    ledger = {}
    for wave in waves:
        for event in wave['recovered']:
            recovered.add(event['pod'])
        warming = sorted(pod for pod, minute in ready_at.items()
                         if pod in members and pod not in recovered and minute > wave['minute'])
        ledger[wave['index']] = warming
        for move in wave['moves']:
            ready_at[move['pod']] = move['ready_at']
    return ledger


def _disposition(snapshot, waves, risk):
    """依据本服务自身的预算证据判断可等待恢复还是必须改落点。

    对每条拒绝预算，假设所有暖机副本都回暖后再承受本波损失：稳态仍低于保底，
    说明等待无解、必须更换节点落点；否则等待回暖即可恢复。结论只引用本服务
    涉及的预算行，不沿用同一落点上其他服务的处置建议。
    """
    if risk is None:
        return 'no_risk'
    wave = next(item for item in waves if item['index'] == risk['wave'])
    members = {move['pod'] for entry in waves for move in entry['moves']}
    warming = set(_warming_ledger(waves, members).get(wave['index'], []))
    budgets = {scoped(budget): budget for budget in snapshot.data['budgets']}
    denied = [row for row in wave['budgets'] if not row['allowed']]
    structural = []
    for row in denied:
        budget = budgets[row['budget']]
        selected_warming = sum(
            1 for pod in snapshot.data['pods']
            if pod['mode'] == 'managed' and matches(budget, pod)
            and scoped(pod) in warming and scoped(pod) not in row['lost'])
        steady_after = row['ready'] + selected_warming - len(row['lost'])
        if steady_after < row['minimum']:
            structural.append(row['budget'])
    return 'change_target' if structural else 'wait_recovery'


def _alternatives(snapshot, pressure, service_pods, drained):
    """为受影响副本给出备选落点：在已撤离节点集合之外重新核对资格与原因。"""
    state = State.from_snapshot(snapshot, pressure['offline'])
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    capacity = NodeCapacity(nodes, state.replicas.values(), reservations(pressure))
    choices = []
    for key in service_pods:
        replica = state.replicas[key]
        branch = state.branch(sorted(set(drained) | {replica.node}))
        rows = [evaluate(replica.pod, node, branch, volumes, capacity) for node in nodes.values()]
        eligible = [row['node'] for row in rows if row['eligible']]
        choices.append(dict(pod=key, current_node=replica.node, eligible_nodes=eligible,
                            candidates=rows))
    return choices


def build_service_view(archive, record):
    snapshot = archive.input(record['inputs']['snapshot'])
    result = record['result']
    drained = result['drained']
    pressure = record['inputs']['pressure']
    shared_budgets = {scoped(budget) for budget in snapshot.data['budgets']
                      if _budget_owner_count(snapshot, budget) > 1}
    services = []
    for service_key, pods in sorted(_service_pods(snapshot).items()):
        members = set(pods)
        waves = _service_events(result, members)
        risk = _first_risk(waves)
        for wave in waves:
            for row in wave['budgets']:
                row['shared'] = row['budget'] in shared_budgets
        services.append(dict(
            service=service_key,
            workload=snapshot.by('workloads')[service_key],
            pods=pods,
            first_risk=risk,
            disposition=_disposition(snapshot, waves, risk),
            waves=waves,
            alternatives=_alternatives(snapshot, pressure, pods, drained),
        ))
    return dict(snapshot=snapshot.id, ruleset=record['inputs']['ruleset'],
                status=result['status'], services=services)


def classify_retry(snapshot, record, raw):
    """比较原方案与新方案的输入差异，给出可分清的重试类别。"""
    body = obj(raw, '重试请求')
    if 'pressure' in body:
        raise InputError('重试只能改波次方案，压力条件沿用原预演')
    original = record['inputs']['waves']
    revised = read_plan(body, snapshot)
    if len(original) != len(revised):
        kind = TARGET_CHANGED
    else:
        original_targets = [wave['nodes'] for wave in original]
        revised_targets = [wave['nodes'] for wave in revised]
        original_waits = [wave['wait'] for wave in original]
        revised_waits = [wave['wait'] for wave in revised]
        if original_targets != revised_targets:
            kind = TARGET_CHANGED
        elif original_waits != revised_waits:
            kind = WAIT_CHANGED
        else:
            kind = VIEW_ONLY
    return dict(kind=kind, label=RETRY_KIND[kind],
                same_inputs=revised == original,
                original=dict(waves=original, pressure=record['inputs']['pressure']),
                revised=dict(waves=revised, pressure=record['inputs']['pressure']))
