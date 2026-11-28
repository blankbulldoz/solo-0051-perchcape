from dataclasses import asdict

from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


def assign(snapshot, branch, moving, reserves, trace=None):
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    workloads = snapshot.by('workloads')
    node_capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)

    def options(replica):
        return [evaluate(replica.pod, node, branch, volumes, node_capacity) for node in nodes.values()]

    def record(key, replica, rows, choice):
        if trace is None:
            return
        trace.append(dict(
            kind='place', pod=key, from_node=replica.node, request=asdict(request(replica.pod)),
            available={name: asdict(node_capacity.available(name)) for name in nodes},
            eligible=sorted(row['node'] for row in rows if row['eligible']), chosen=choice))

    # Place the most constrained replicas first, then the largest requests.
    def order(item):
        key, replica = item
        need = request(replica.pod)
        return (sum(row['eligible'] for row in options(replica)), -need.memory, -need.cpu, key)

    keys = [key for key, _ in sorted(moving.items(), key=order)]
    if trace is not None:
        trace.append(dict(kind='order', wave=None,
                          available={name: asdict(node_capacity.available(name)) for name in nodes},
                          pods=[dict(pod=key, request=asdict(request(moving[key].pod)),
                                     eligible=sorted(row['node'] for row in options(moving[key])
                                                     if row['eligible']))
                                for key in keys]))

    moves = []
    for key in keys:
        replica = moving[key]
        rows = options(replica)
        fits = [row['node'] for row in rows if row['eligible']]
        if not fits:
            record(key, replica, rows, None)
            return [], dict(code='no_placement', pod=key, candidates=rows, attempted=moves)

        def preference(name):
            free = node_capacity.available(name)
            return (free.memory, free.cpu, free.slots, name)

        node = min(fits, key=preference)
        record(key, replica, rows, node)
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        replacement = replica.replace_on(node, branch.minute, warmup)
        branch.replicas[key] = replacement
        node_capacity.consume(node, request(pod))
        moves.append(dict(pod=key, from_node=replica.node, to_node=node, generation=replacement.generation,
                          ready_at=replacement.ready_at))
    return moves, None
