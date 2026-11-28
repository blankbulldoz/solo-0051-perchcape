from . import difference, scenario
from .availability import check
from .candidates import evaluate
from .capacity import NodeCapacity
from .errors import InputError
from .fields import integer, text
from .state import State


def capacity_view(snapshot, stress, minute=0):
    state = State.from_snapshot(snapshot, stress['offline'])
    nodes = snapshot.by('nodes')
    ledger = scenario.ledger(stress)
    reserves = scenario.reservations(stress)
    return state, nodes, NodeCapacity(nodes, state.replicas.values(), reserves, ledger, minute)


def inspect(snapshot, raw, pod_key=None, moment=0):
    stress = scenario.pressure(raw, snapshot)
    minute = integer(moment, '核对分钟', 0, 10_080)
    ledger = scenario.ledger(stress)
    state, nodes, node_capacity = capacity_view(snapshot, stress, minute)
    volumes = snapshot.by('volumes')
    rows = []
    for name, node in nodes.items():
        details = node_capacity.details(name)
        if ledger.commitments:
            details['minute'] = minute
        rows.append(dict(name=name, zone=node['zone'], schedulable=node['schedulable'],
                         offline=name in state.offline, **details))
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


def compare(archive, left, right):
    return difference.compare(archive.input(left), archive.input(right))
