from . import difference, inheritance, scenario
from .availability import check
from .candidates import evaluate
from .capacity import NodeCapacity
from .errors import InputError
from .fields import text
from .state import State


def inspect(snapshot, raw, pod_key=None):
    stress = scenario.pressure(raw, snapshot)
    state = State.from_snapshot(snapshot, stress['offline'])
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    node_capacity = NodeCapacity(nodes, state.replicas.values(), scenario.reservations(stress))
    rows = [dict(name=name, zone=node['zone'], schedulable=node['schedulable'],
                 offline=name in state.offline, **node_capacity.details(name)) for name, node in nodes.items()]
    budgets = check(snapshot.data['budgets'], snapshot.by('workloads'), state, ())
    result = dict(snapshot=snapshot.id, nodes=rows, budgets=budgets)
    if pod_key is not None:
        key = text(pod_key, 'Pod 标识')
        replica = state.replicas.get(key)
        if replica is None:
            raise InputError(f'未知 Pod {pod_key}')
        # Model a move, so the current node is closed to its own replacement.
        branch = state.branch([replica.node])
        result['candidates'] = [evaluate(replica.pod, node, branch, volumes, node_capacity)
                                for node in nodes.values()]
    return result


def compare(archive, left, right, evidence=None):
    old, new = archive.input(left), archive.input(right)
    result = difference.compare(old, new)
    if evidence is not None:
        record = archive.get(text(evidence, '预演证据'))
        if record['inputs']['snapshot'] != old.id:
            raise InputError('预演证据未绑定左侧快照')
        result['inheritance'] = inheritance.prove(old, new, record)
    return result
