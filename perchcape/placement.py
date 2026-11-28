from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


def prepare(state, targets, moving):
    """Return a rehearsable branch: targets closed, moving replicas withdrawn."""
    branch = state.branch(targets)
    for key in moving:
        del branch.replicas[key]
    return branch


def assign(snapshot, branch, moving, reserves, volumes=None):
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes') if volumes is None else volumes
    workloads = snapshot.by('workloads')
    node_capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)

    def options(replica):
        return [evaluate(replica.pod, node, branch, volumes, node_capacity) for node in nodes.values()]

    # Place the most constrained replicas first, then the largest requests.
    def order(item):
        key, replica = item
        need = request(replica.pod)
        return (sum(row['eligible'] for row in options(replica)), -need.memory, -need.cpu, key)

    moves = []
    for key, replica in sorted(moving.items(), key=order):
        rows = options(replica)
        fits = [row['node'] for row in rows if row['eligible']]
        if not fits:
            return moves, dict(code='no_placement', pod=key, candidates=rows, attempted=moves)

        def preference(name):
            free = node_capacity.available(name)
            return (free.memory, free.cpu, free.slots, name)

        node = min(fits, key=preference)
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        replacement = replica.replace_on(node, branch.minute, warmup)
        branch.replicas[key] = replacement
        node_capacity.consume(node, request(pod))
        moves.append(dict(pod=key, from_node=replica.node, to_node=node, generation=replacement.generation,
                          ready_at=replacement.ready_at))
    return moves, None
