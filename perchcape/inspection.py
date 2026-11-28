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
    node_capacity = NodeCapacity(nodes, state.replicas.values(), scenario.reservations(stress))
    rows = [dict(name=name, zone=node['zone'], schedulable=node['schedulable'],
                 offline=name in state.offline, **node_capacity.details(name)) for name, node in nodes.items()]
    storage_state = storage.StorageState.from_snapshot(snapshot)
    if storage_state.active:
        for row in rows:
            row['mounts'] = storage_state.mounted_drivers(row['name'])
            row['mount_limits'] = nodes[row['name']].get('mount_limits', {})
    budgets = check(snapshot.data['budgets'], snapshot.by('workloads'), state, ())
    result = dict(snapshot=snapshot.id, nodes=rows, budgets=budgets)
    if pod_key is not None:
        key = text(pod_key, 'Pod 标识')
        replica = state.replicas.get(key)
        if replica is None:
            raise InputError(f'未知 Pod {pod_key}')
        # Model a move, so the current node is closed to its own replacement.
        branch = state.branch([replica.node])
        candidates = [evaluate(replica.pod, node, branch, volumes, node_capacity)
                      for node in nodes.values()]
        if storage_state.active:
            # 单独迁移该 Pod 时，它在原节点上的附件会先行解绑。
            view = storage_state.view(frozenset([replica.node]))
            for row in candidates:
                eligible, temporary, reasons = view.evaluate(replica.pod, nodes[row['node']])
                row['reasons'].extend(reasons)
                row['temporary'] = temporary
                row['eligible'] = row['eligible'] and eligible
        result['candidates'] = candidates
    return result


def compare(archive, left, right):
    return difference.compare(archive.input(left), archive.input(right))
