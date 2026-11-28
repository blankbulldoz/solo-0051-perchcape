"""Impact report for a partial correction: which candidates, budgets and archived plans move."""
from dataclasses import asdict

from .availability import check
from .candidates import evaluate
from .capacity import NodeCapacity
from .identity import scoped
from .snapshot import KINDS, object_key
from .state import State


def _index(snapshot):
    return {kind: snapshot.by(kind) for kind in KINDS}


def changed_keys(base, child, overlay):
    """Objects that differ between parent and child, plus everything the correction touched."""
    old, new = _index(base), _index(child)
    keys = {kind: set() for kind in KINDS}
    for kind in KINDS:
        for key in old[kind].keys() | new[kind].keys():
            if old[kind].get(key) != new[kind].get(key):
                keys[kind].add(key)
        keys[kind].update(overlay['withdraw'][kind])
        keys[kind].update(object_key(kind, item) for item in overlay['assert_'][kind])
    return keys


def _objects(base, child, keys):
    """Changed objects, with same-name/different-UID members marked as replaced instances."""
    old, new = _index(base), _index(child)
    rows = []
    for kind in KINDS:
        for key in sorted(keys[kind]):
            before, after = old[kind].get(key), new[kind].get(key)
            if after is None:
                operation = 'removed'
            elif before is None:
                operation = 'added'
            elif before.get('uid') != after.get('uid'):
                operation = 'replaced'
            else:
                operation = 'changed'
            row = dict(kind=kind, key=key, operation=operation, before=before, after=after)
            if operation == 'changed':
                row['fields'] = sorted(field for field in set(before) | set(after)
                                       if before.get(field) != after.get(field))
            rows.append(row)
    return rows


def _affected_pods(base, child, keys):
    """Pods that mention a changed node, owner or volume, on either side of the correction."""
    pods = set(keys['pods'])
    for snapshot in (base, child):
        for pod in snapshot.data['pods']:
            name = scoped(pod)
            prefix = pod['namespace'] + '/'
            owner = prefix + pod['owner'] if pod['owner'] else None
            if pod['node'] in keys['nodes'] or owner in keys['workloads']:
                pods.add(name)
            if any(prefix + volume in keys['volumes'] for volume in pod['volumes']):
                pods.add(name)
    return sorted(pods)


def _candidate_map(snapshot, pods):
    state = State.from_snapshot(snapshot, set())
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    capacity = NodeCapacity(nodes, state.replicas.values(), {})
    rows = {}
    for key in pods:
        replica = state.replicas.get(key)
        if replica is None or replica.pod['mode'] != 'managed':
            continue
        branch = state.branch([replica.node])
        rows[key] = {name: evaluate(replica.pod, node, branch, volumes, capacity)
                     for name, node in nodes.items()}
    return rows


def _uid(snapshot, key):
    pod = snapshot.by('pods').get(key)
    return pod['uid'] if pod else None


def _eligible(rows):
    return sorted(name for name, row in (rows or {}).items() if row['eligible'])


def _candidates(base, child, pods):
    before = _candidate_map(base, pods)
    after = _candidate_map(child, pods)
    entries = []
    for key in pods:
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        rows = [dict(node=name, before=(old or {}).get(name), after=(new or {}).get(name))
                for name in sorted(set(old or {}) | set(new or {}))
                if (old or {}).get(name) != (new or {}).get(name)]
        entries.append(dict(pod=key, uid_before=_uid(base, key), uid_after=_uid(child, key),
                            before=_eligible(old), after=_eligible(new),
                            gained=sorted(set(_eligible(new)) - set(_eligible(old))),
                            lost=sorted(set(_eligible(old)) - set(_eligible(new))),
                            changed=rows))
    return entries


def _node_rows(snapshot):
    state = State.from_snapshot(snapshot, set())
    nodes = snapshot.by('nodes')
    capacity = NodeCapacity(nodes, state.replicas.values(), {})
    return {name: dict(zone=node['zone'], schedulable=node['schedulable'],
                       used=asdict(capacity.used[name]), free=asdict(capacity.available(name)))
            for name, node in nodes.items()}


def _capacity(base, child, keys, pods):
    old, new = _node_rows(base), _node_rows(child)
    touched = set(keys['nodes'])
    for key in pods:
        for snapshot in (base, child):
            pod = snapshot.by('pods').get(key)
            if pod:
                touched.add(pod['node'])
    entries = []
    for name in sorted(touched):
        before, after = old.get(name), new.get(name)
        if before == after:
            continue
        delta = {field: after['free'][field] - before['free'][field] for field in after['free']} \
            if before and after else None
        entries.append(dict(node=name, before=before, after=after, free_delta=delta))
    return entries


def _budget_rows(snapshot):
    budgets = snapshot.data['budgets']
    rows = check(budgets, snapshot.by('workloads'), State.from_snapshot(snapshot, set()), ())
    return {(budget['namespace'], budget['name']): row for budget, row in zip(budgets, rows)}


def _budgets(base, child):
    old, new = _budget_rows(base), _budget_rows(child)
    entries = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        fields = sorted(field for field in set(before or {}) | set(after or {})
                        if (before or {}).get(field) != (after or {}).get(field))
        entries.append(dict(budget=f'{key[0]}/{key[1]}', before=before, after=after, fields=fields))
    return entries


def _replacements(base, child):
    rows = []
    for kind in ('nodes', 'pods'):
        old, new = base.by(kind), child.by(kind)
        for key in sorted(old.keys() & new.keys()):
            if old[key].get('uid') != new[key].get('uid'):
                rows.append(dict(kind=kind, key=key,
                                 uid_before=old[key]['uid'], uid_after=new[key]['uid']))
    return rows


def analyse(base, child, overlay):
    keys = changed_keys(base, child, overlay)
    pods = _affected_pods(base, child, keys)
    return dict(objects=_objects(base, child, keys),
                replacements=_replacements(base, child),
                capacity=_capacity(base, child, keys, pods),
                budgets=_budgets(base, child),
                candidates=_candidates(base, child, pods),
                affected_pods=pods)


def candidates_for(snapshot, pods):
    """Eligible targets for the given pods as the snapshot stands today."""
    return {pod: _eligible(rows) for pod, rows in _candidate_map(snapshot, pods).items()}


def refresh(snapshot, record):
    """Re-run an archived rehearsal against a corrected snapshot, same plan and stress."""
    from . import rehearsal
    inputs = record['inputs']
    result = rehearsal.simulate(snapshot, inputs['waves'], inputs['pressure'])
    return dict(rehearsal=record['id'], previous=record['result']['status'],
                status=result['status'], changed=result != record['result'], result=result)



