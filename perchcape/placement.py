from dataclasses import asdict

from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


def assign(snapshot, branch, moving, reserves):
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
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
    placements = []
    for step, (key, replica) in enumerate(sorted(moving.items(), key=order), start=1):
        rows = options(replica)
        fits = [row['node'] for row in rows if row['eligible']]
        if not fits:
            placements.append(dict(step=step, pod=key, from_node=replica.node, to_node=None,
                                   eligible=[], candidates=rows))
            return [], dict(code='no_placement', pod=key, candidates=rows, attempted=moves), placements

        def preference(name):
            free = node_capacity.available(name)
            return (free.memory, free.cpu, free.slots, name)

        node = min(fits, key=preference)
        before = node_capacity.details(node)
        pod = replica.pod
        warmup = workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
        replacement = replica.replace_on(node, branch.minute, warmup)
        branch.replicas[key] = replacement
        node_capacity.consume(node, request(pod))
        move = dict(pod=key, from_node=replica.node, to_node=node, generation=replacement.generation,
                    ready_at=replacement.ready_at)
        moves.append(move)
        placements.append(dict(step=step, pod=key, from_node=replica.node, to_node=node, eligible=fits,
                               candidates=rows, free_before=before['free'],
                               free_after=asdict(node_capacity.available(node))))
    return moves, None, placements
