from . import difference, scenario, storage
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
    reserves = scenario.reservations(stress)
    node_capacity = NodeCapacity(nodes, state.replicas.values(), reserves)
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
        targets = {replica.node}
        branch = state.branch(targets)
        result['candidates'] = [evaluate(replica.pod, node, branch, volumes, node_capacity)
                                for node in nodes.values()]
        if not any(row['eligible'] for row in result['candidates']):
            advice = storage.advise(snapshot, state, targets, {key: replica}, reserves,
                                    focus=key, observed=result['candidates'])
            if advice:
                result['storage'] = advice
    return result


def compare(archive, left, right):
    return difference.compare(archive.input(left), archive.input(right))
