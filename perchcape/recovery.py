"""Plan a safe partial reverse of an archived, completed maintenance rehearsal.

Recovery starts from the frozen result rather than re-planning, and undoes the
completed waves in reverse order so a replica that moved more than once is
walked back one hop at a time. Only original nodes the operator explicitly
reopens are considered. A hop is emitted only when it keeps every readiness
budget intact and does not remove the last ready copy of a service; copies that
are still warming are returned first because they contribute no readiness.

Each returned step carries the budget evidence that admitted it, and the outcome
separates original instances that vanished (with their sampled UID), current
replacements that stay in place (with their generation), and the new instances
created by returning to a reopened node.
"""
from copy import copy
from dataclasses import replace

from .availability import check
from .budget_policy import matches, threshold
from .capacity import NodeCapacity
from .candidates import evaluate
from .errors import InputError, IntegrityError
from .fields import obj, texts
from .identity import scoped
from .timeline import pending


def read(raw):
    data = obj(raw, '恢复预演')
    reopened = texts(data.get('reopened', []), '重新开放节点')
    unrecoverable = texts(data.get('unrecoverable', []), '无法恢复节点')
    overlap = set(reopened) & set(unrecoverable)
    if overlap:
        raise InputError(f'节点不能同时标记为已重新开放和无法恢复：{", ".join(sorted(overlap))}')
    if not reopened and not unrecoverable:
        raise InputError('请至少标记一个已重新开放或无法恢复的原节点')
    return dict(reopened=reopened, unrecoverable=unrecoverable)


def _sole_ready(state, key):
    """True when replacing this replica now would leave its service with no ready copy."""
    replica = state.replicas[key]
    if replica.pod['mode'] != 'managed' or replica.pod['owner'] is None:
        return False
    owner = (replica.pod['namespace'], replica.pod['owner'])
    ready = [name for name, item in state.replicas.items()
             if (item.pod['namespace'], item.pod['owner']) == owner and state.is_ready(item)]
    return ready == [key]


def _budget_after(budgets, workloads, state, removed, added):
    """Re-check budgets for an atomic replacement, not for a bare eviction."""
    rows = []
    for budget in budgets:
        selected = {key: replica for key, replica in state.replicas.items() if matches(budget, replica.pod)}
        owners = {f'{replica.pod["namespace"]}/{replica.pod["owner"]}' for replica in selected.values()}
        desired = sum(workloads[key]['desired'] for key in owners)
        minimum = threshold(budget, desired)
        ready = {key for key, replica in selected.items() if state.is_ready(replica)}
        arriving = {key for key, replica in added
                    if matches(budget, replica.pod) and state.is_ready(replica)}
        after = (ready - set(removed)) | arriving
        rows.append(dict(budget=scoped(budget), desired=desired, minimum=minimum, ready=len(ready),
                         after=len(after), lost=sorted(ready & set(removed)),
                         gained=sorted(arriving - set(selected)),
                         affected=sorted(set(selected) & set(removed)), allowed=len(after) >= minimum))
    return rows


def _history(source):
    """Moves per replica in wave order; the last one is where the copy lives now."""
    history = {}
    for wave in source['waves']:
        if wave['status'] != 'completed':
            continue
        for move in wave['moves']:
            history.setdefault(move['pod'], []).append(dict(move, wave=wave['index']))
    return history


def _topology(snapshot, state, reserves, workloads, restored):
    nodes = snapshot.by('nodes')
    originals = snapshot.by('pods')
    capacity = NodeCapacity(nodes, state.replicas.values(), reserves)
    node_rows = [dict(name=name, zone=node['zone'],
                      status='offline' if name in state.offline else 'drained' if name in state.drained else 'open',
                      pods=sorted(key for key, replica in state.replicas.items() if replica.node == name),
                      **capacity.details(name))
                 for name, node in nodes.items()]
    replicas = []
    for key, replica in sorted(state.replicas.items()):
        if key in restored and replica.node == originals[key]['node']:
            instance = 'restored'
        elif replica.generation:
            instance = 'replacement'
        else:
            instance = 'original'
        replicas.append(dict(pod=key, node=replica.node, uid=replica.pod['uid'],
                             generation=replica.generation, ready_at=replica.ready_at,
                             ready=state.is_ready(replica), instance=instance, sole_ready=_sole_ready(state, key)))
    return dict(snapshot=snapshot.id, minute=state.minute, nodes=node_rows, replicas=replicas,
                drained=sorted(state.drained), offline=sorted(state.offline), pending=pending(state),
                availability=check(snapshot.data['budgets'], workloads, state, ()))


def simulate(snapshot, state, source, reserves, request):
    history = _history(source)
    drained = set(source['drained'])
    if not history or not drained:
        raise InputError('该预演没有已完成的撤离波次，无法生成恢复预演')
    nodes = snapshot.by('nodes')
    requested = set(request['reopened']) | set(request['unrecoverable'])
    unknown = requested - nodes.keys()
    if unknown:
        raise InputError(f'涉及未知节点 {", ".join(sorted(unknown))}')
    never_drained = requested - drained
    if never_drained:
        raise InputError(f'节点未在此预演的已完成波次中撤离：{", ".join(sorted(never_drained))}')

    work = replace(state, replicas=copy(state.replicas),
                   drained=drained - set(request['reopened']), minute=source['end_minute'])
    for key in history:
        if key not in work.replicas:
            raise IntegrityError(f'预演状态缺少迁移副本 {key}')

    volumes = snapshot.by('volumes')
    workloads = snapshot.by('workloads')
    pods = snapshot.by('pods')
    completed = [wave['index'] for wave in source['waves'] if wave['status'] == 'completed']
    steps, retained, recovered = [], [], set()
    broken = set()  # replicas whose later hop could not be undone; earlier hops may not skip past it
    restorable = 0

    def rank(key):
        if not work.is_ready(work.replicas[key]):
            return 0  # still warming: returning it costs no readiness
        return 2 if _sole_ready(work, key) else 1

    for index in reversed(completed):
        wave = next(item for item in source['waves'] if item['index'] == index)
        moves = sorted(wave['moves'], key=lambda item: (rank(item['pod']), item['pod']))
        for move in moves:
            key = move['pod']
            replica = work.replicas[key]
            facts = dict(pod=key, node=replica.node, original_node=move['from_node'], wave=index,
                         generation=replica.generation, ready_at=replica.ready_at,
                         ready=work.is_ready(replica), sole_ready=_sole_ready(work, key))
            if key in broken:
                retained.append(facts | dict(code='chain_retained'))
                continue
            if move['from_node'] in request['unrecoverable']:
                retained.append(facts | dict(code='node_unrecoverable'))
                broken.add(key)
                continue
            if move['from_node'] not in request['reopened']:
                retained.append(facts | dict(code='node_still_closed'))
                broken.add(key)
                continue
            restorable += 1
            if facts['sole_ready']:
                retained.append(facts | dict(code='sole_ready'))
                broken.add(key)
                continue

            trial = replace(work, replicas=copy(work.replicas))
            del trial.replicas[key]
            verdict = evaluate(replica.pod, nodes[move['from_node']], trial,
                               volumes, NodeCapacity(nodes, trial.replicas.values(), reserves))
            if not verdict['eligible']:
                retained.append(facts | dict(code='no_placement', reasons=verdict['reasons']))
                broken.add(key)
                continue
            warmup = workloads[f'{replica.pod["namespace"]}/{replica.pod["owner"]}']['warmup']
            replacement = replica.replace_on(move['from_node'], work.minute, warmup)
            budgets = _budget_after(snapshot.data['budgets'], workloads, work,
                                    removed={key}, added=[(key, replacement)])
            failed = [entry['budget'] for entry in budgets if not entry['allowed']]
            if failed:
                retained.append(facts | dict(code='budget', budgets=failed))
                broken.add(key)
                continue
            trial.replicas[key] = replacement
            work = trial
            recovered.add(key)
            steps.append(dict(order=len(steps) + 1, pod=key, node=move['from_node'],
                              from_node=replica.node, wave=index, generation=replacement.generation,
                              ready_at=replacement.ready_at, minute=work.minute, budgets=budgets))

    restored = [dict(pod=step['pod'], node=step['node'], generation=step['generation'],
                     ready_at=step['ready_at'], from_node=step['from_node'])
                for step in steps]
    replacements = [dict(pod=entry['pod'], uid=work.replicas[entry['pod']].pod['uid'],
                         node=entry['node'], generation=entry['generation'],
                         ready=entry['ready'], code=entry['code'])
                    for entry in retained]
    disappeared = [dict(pod=key, uid=pods[key]['uid'], node=pods[key]['node'],
                        last_node=work.replicas[key].node, generation=work.replicas[key].generation,
                        waves=[move['wave'] for move in moves])
                   for key, moves in sorted(history.items())]
    return dict(
        ruleset=source['ruleset'], status='completed' if len(steps) == restorable else 'partial',
        source=dict(status=source['status'], end_minute=source['end_minute'], completed_waves=completed),
        reopened=request['reopened'], unrecoverable=request['unrecoverable'], restorable=restorable,
        disappeared=disappeared, steps=steps, retained=retained,
        restored=restored, replacements=replacements,
        topology=_topology(snapshot, work, reserves, workloads, recovered))
