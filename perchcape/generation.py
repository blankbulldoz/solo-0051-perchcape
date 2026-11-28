from copy import copy
from dataclasses import replace

from . import GENERATION_RULESET
from .availability import check
from .candidates import evaluate
from .capacity import NodeCapacity
from .matrix import node_pool_map, pools_by_name
from .resources import Resources
from .state import State
from .timeline import advance, pending


def target_pools(pools):
    return sorted(name for name, pool in pools.items() if pool['role'] == 'target')


def owned(pod, wkey):
    namespace, _, name = wkey.partition('/')
    return pod['mode'] == 'managed' and pod['namespace'] == namespace and pod['owner'] == name


def workload_pods(snapshot, wkey):
    return [pod for pod in snapshot.data['pods'] if owned(pod, wkey)]


def workload_gates(snapshot, matrix, wkey, pool_name, pools, components, state, patching=()):
    pool = pools[pool_name]
    nodes = snapshot.by('nodes')
    landing = [name for name in pool['nodes']
               if name not in state.drained and name not in state.offline
               and name not in patching and nodes[name]['schedulable']]
    gates = []
    containers = matrix['workloads'][wkey]['containers']
    for cname in sorted(containers):
        container = containers[cname]
        if pool['arch'] not in container['arches']:
            gates.append(dict(code='image', container=cname,
                              arches=container['arches'], pool_arch=pool['arch']))
        for comp in sorted(container['components']):
            accepted = container['components'][comp]
            present = sorted({components[name][comp] for name in landing if comp in components[name]})
            if not any(components[name].get(comp) in accepted for name in landing):
                gates.append(dict(code='component', container=cname, component=comp,
                                  accepts=accepted, pool_has=present))
    volumes = snapshot.by('volumes')
    zones = sorted({nodes[name]['zone'] for name in landing})
    rows = []
    for pod in workload_pods(snapshot, wkey):
        for name in pod['volumes']:
            volume = volumes[f'{pod["namespace"]}/{name}']
            key = f'{pod["namespace"]}/{name}'
            if any(row['volume'] == key for row in rows):
                continue
            ok = bool(set(volume['zones']) & set(zones))
            rows.append(dict(volume=key, zones=volume['zones'], ok=ok))
            if not ok:
                gates.append(dict(code='volume', volume=key, zones=volume['zones'], pool_zones=zones))
    return gates, rows


def assess(snapshot, matrix, pools, components, state):
    rows = []
    for wkey in sorted(matrix['workloads']):
        entries = []
        for name in target_pools(pools):
            gates, volumes = workload_gates(snapshot, matrix, wkey, name, pools, components, state)
            entries.append(dict(pool=name, status='held' if gates else 'ready',
                                gates=gates, volumes=volumes))
        rows.append(dict(workload=wkey, pools=entries))
    return rows


def generation_evaluate(pod, wkey, node, pool, matrix, components, patching, state, volumes, capacity):
    row = evaluate(pod, node, state, volumes, capacity)
    reasons = row['reasons']
    if node['name'] in patching:
        reasons.append(dict(code='node_patching'))
    containers = matrix['workloads'][wkey]['containers']
    for cname in sorted(containers):
        container = containers[cname]
        if pool['arch'] not in container['arches']:
            reasons.append(dict(code='image_arch', container=cname,
                                arches=container['arches'], pool_arch=pool['arch']))
        for comp in sorted(container['components']):
            accepted = container['components'][comp]
            provides = components[node['name']].get(comp)
            if provides not in accepted:
                reasons.append(dict(code='component_version', container=cname, component=comp,
                                    accepts=accepted, provides=provides))
    row['eligible'] = not reasons
    return row


def rollback_margin(snapshot, pools, membership, state):
    nodes = snapshot.by('nodes')
    capacity = NodeCapacity(nodes, state.replicas.values(), {})
    total = Resources()
    names = []
    for name in sorted(nodes):
        pool = pools[membership[name]]
        if pool['role'] != 'source' or name in state.drained or name in state.offline:
            continue
        free = capacity.available(name)
        total = total + free
        names.append(name)
    return dict(cpu=total.cpu, memory=total.memory, slots=total.slots), names


def place(snapshot, matrix, pools, components, patching, branch, wkey, target, key):
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    pool = pools[target]
    capacity = NodeCapacity(nodes, branch.replicas.values(), {})
    rows = [generation_evaluate(branch.replicas[key].pod, wkey, nodes[name], pool, matrix,
                                components, patching, branch, volumes, capacity)
            for name in pool['nodes']]
    fits = [row['node'] for row in rows if row['eligible']]
    if not fits:
        return None, rows

    def preference(name):
        free = capacity.available(name)
        return (free.memory, free.cpu, free.slots, name)

    return min(fits, key=preference), rows


def run_batch(snapshot, plan, pools, membership, state, components, batch):
    matrix = plan['matrix']
    facts = dict(wait=batch['wait'], move=batch['move'], patch=batch['patch'], retire=batch['retire'],
                 steps=[], patched=[], retired=[], minute=None, blocker=None)
    recovered = advance(state, batch['wait'])
    facts['minute'] = state.minute
    patching = set(batch['patch'])
    held = []
    for move in batch['move']:
        gates, _ = workload_gates(snapshot, matrix, move['workload'], move['to'],
                                  pools, components, state, patching)
        if gates:
            held.append(dict(workload=move['workload'], to=move['to'], gates=gates))
    if held:
        return state, components, facts | dict(status='blocked', recovered=recovered,
                                               blocker=dict(code='compat', held=held))
    branch = replace(state, replicas=copy(state.replicas))
    workloads = snapshot.by('workloads')
    budgets = snapshot.data['budgets']
    warmed = []
    for move in batch['move']:
        wkey = move['workload']
        step = dict(workload=wkey, to=move['to'], pods=[])
        keys = sorted(key for key, replica in branch.replicas.items() if owned(replica.pod, wkey))
        for key in keys:
            replica = branch.replicas[key]
            rows = check(budgets, workloads, branch, {key})
            failed = [row['budget'] for row in rows if not row['allowed']]
            if failed:
                return state, components, facts | dict(status='blocked', recovered=recovered,
                                                       blocker=dict(code='budget', pod=key,
                                                                    workload=wkey, budgets=failed))
            node, candidates = place(snapshot, matrix, pools, components, patching, branch, wkey, move['to'], key)
            if node is None:
                attempted = [pod for done in facts['steps'] for pod in done['pods']] + step['pods']
                return state, components, facts | dict(status='blocked', recovered=recovered,
                                                       blocker=dict(code='no_placement', pod=key, workload=wkey,
                                                                    to=move['to'], candidates=candidates,
                                                                    attempted=attempted))
            warmup = workloads[wkey]['warmup']
            branch.replicas[key] = replica.replace_on(node, branch.minute, warmup)
            step['pods'].append(dict(pod=key, from_node=replica.node, to_node=node,
                                     ready_at=branch.minute + warmup,
                                     budgets=[row for row in rows if row['affected']]))
            warmed.extend(advance(branch, warmup))
        facts['steps'].append(step)
    for node in batch['retire']:
        occupants = {key: replica for key, replica in branch.replicas.items() if replica.node == node}
        pinned = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'pinned')
        if pinned:
            return state, components, facts | dict(status='blocked', recovered=recovered,
                                                   blocker=dict(code='pinned_pod', node=node, pods=pinned))
        managed = sorted(key for key, replica in occupants.items() if replica.pod['mode'] == 'managed')
        if managed:
            return state, components, facts | dict(status='blocked', recovered=recovered,
                                                   blocker=dict(code='retire_occupied', node=node, pods=managed))
        facts['retired'].append(dict(node=node, retained=sorted(occupants)))
    branch.drained |= set(batch['retire'])
    for node in sorted(batch['patch']):
        updated = components[node] | batch['patch'][node]
        breaks = []
        for key in sorted(branch.replicas):
            replica = branch.replicas[key]
            if replica.node != node or replica.pod['mode'] != 'managed':
                continue
            wkey = f'{replica.pod["namespace"]}/{replica.pod["owner"]}'
            containers = matrix['workloads'][wkey]['containers']
            for cname in sorted(containers):
                for comp in sorted(containers[cname]['components']):
                    accepted = containers[cname]['components'][comp]
                    if updated.get(comp) not in accepted:
                        breaks.append(dict(workload=wkey, pod=key, container=cname, component=comp,
                                           accepts=accepted, provides=updated.get(comp)))
        if breaks:
            return state, components, facts | dict(status='blocked', recovered=recovered,
                                                   blocker=dict(code='compat_break', node=node, held=breaks))
        facts['patched'].append(dict(node=node, components=batch['patch'][node]))
    margin, margin_nodes = rollback_margin(snapshot, pools, membership, branch)
    facts['margin'] = margin
    facts['margin_nodes'] = margin_nodes
    floor = plan['rollback_floor']
    if floor and any(margin[kind] < floor[kind] for kind in ('cpu', 'memory', 'slots')):
        return state, components, facts | dict(status='blocked', recovered=recovered,
                                               blocker=dict(code='rollback_floor', margin=margin, floor=floor))
    components = {name: components[name] | batch['patch'].get(name, {}) for name in components}
    return branch, components, facts | dict(status='completed', recovered=recovered + warmed)


def held_workloads(snapshot, matrix, pools, membership, components, state):
    rows = []
    for wkey in sorted(matrix['workloads']):
        nodes = sorted({replica.node for replica in state.replicas.values()
                        if owned(replica.pod, wkey)
                        and pools[membership[replica.node]]['role'] == 'source'})
        if not nodes:
            continue
        entries = []
        for name in target_pools(pools):
            gates, _ = workload_gates(snapshot, matrix, wkey, name, pools, components, state)
            entries.append(dict(pool=name, status='held' if gates else 'ready', gates=gates))
        rows.append(dict(workload=wkey, nodes=nodes, pools=entries))
    return rows


def simulate(snapshot, plan):
    matrix = plan['matrix']
    pools = pools_by_name(matrix)
    membership = node_pool_map(matrix)
    components = {node: dict(pools[pool]['components']) for node, pool in membership.items()}
    state = State.from_snapshot(snapshot, ())
    assessment = assess(snapshot, matrix, pools, components, state)
    batches = []
    blocked = False
    for index, batch in enumerate(plan['batches'], start=1):
        if blocked:
            batches.append(dict(index=index, status='skipped', minute=None, wait=batch['wait'],
                                move=batch['move'], patch=batch['patch'], retire=batch['retire']))
            continue
        state, components, outcome = run_batch(snapshot, plan, pools, membership, state, components, batch)
        batches.append(dict(index=index) | outcome)
        blocked = outcome['status'] == 'blocked'
    margin, margin_nodes = rollback_margin(snapshot, pools, membership, state)
    return dict(ruleset=GENERATION_RULESET, status='blocked' if blocked else 'completed',
                assessment=assessment, batches=batches,
                held=held_workloads(snapshot, matrix, pools, membership, components, state),
                rollback_margin=margin, rollback_nodes=margin_nodes,
                end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
