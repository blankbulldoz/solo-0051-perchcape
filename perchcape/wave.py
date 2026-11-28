from .availability import check
from .placement import assign
from .timeline import advance, pending


def rehearse(snapshot, state, wave, reserves, ledger=None):
    targets = set(wave['nodes'])
    recovery = advance(state, wave['wait'])
    facts = dict(nodes=wave['nodes'], wait=wave['wait'], minute=state.minute, recovered=recovery,
                 moves=[], retained=[], budgets=[], blocker=None)
    if ledger is not None and ledger.commitments:
        facts['commitments'] = commitment_facts(ledger, targets, state.minute)
    offline = targets & state.offline
    if offline:
        return state, facts | dict(status='blocked', blocker=dict(code='target_offline', nodes=sorted(offline)))
    occupants = {key: replica for key, replica in state.replicas.items() if replica.node in targets}
    pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
    if pinned:
        return state, facts | dict(status='blocked', blocker=dict(code='pinned_pod', pods=pinned))
    moving = {key: replica for key, replica in occupants.items() if replica.pod['mode'] == 'managed'}
    facts['retained'] = sorted(set(occupants) - moving.keys())
    facts['budgets'] = check(snapshot.data['budgets'], snapshot.by('workloads'), state, moving)
    failed = [row['budget'] for row in facts['budgets'] if not row['allowed']]
    if failed:
        return state, facts | dict(status='blocked', blocker=dict(code='budget', budgets=failed))
    candidate = state.branch(targets)
    for key in moving:
        del candidate.replicas[key]
    moves, blocker = assign(snapshot, candidate, moving, reserves, ledger, state.minute)
    if blocker:
        return state, facts | dict(status='blocked', blocker=blocker)
    return candidate, facts | dict(status='completed', moves=moves, pending=pending(candidate))


def commitment_facts(ledger, targets, minute):
    """本波分钟内所有生效承诺的节点：含撤离目标与可能承接替身的目标节点。

    已撤回或已过期的承诺不进入 facts，避免幽灵占用；撤回项在节点有其他
    生效承诺时随 segment_details 留痕，没有其他承诺时该节点本波不占资源。
    """
    facts = []
    names = sorted({item.node for item in ledger.commitments})
    for name in names:
        active = ledger.active(name, minute)
        if not active:
            continue
        segments, withdrawn = ledger.segment_details(name)
        facts.append(dict(node=name, target=name in targets, minute=minute,
                          cases=sorted(item.case for item in active),
                          overlaps=ledger.overlaps(name, minute),
                          segments=segments, withdrawn=withdrawn))
    return facts
