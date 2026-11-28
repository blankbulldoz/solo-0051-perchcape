from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


def assign(snapshot, branch, moving, reserves, ledger=None, minute=0):
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    workloads = snapshot.by('workloads')
    node_capacity = NodeCapacity(nodes, branch.replicas.values(), reserves, ledger, minute)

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
            blocker = dict(code='no_placement', pod=key, candidates=rows, attempted=moves)
            if ledger is not None and ledger.commitments:
                blocker['commitment_overlaps'] = overlap_evidence(rows, ledger, minute)
            return [], blocker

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


def overlap_evidence(candidate_rows, ledger, minute):
    """汇总各候选节点在该分钟生效的承诺及重叠区间。"""
    evidence = []
    for row in candidate_rows:
        name = row['node']
        active = ledger.active(name, minute)
        if not active:
            continue
        evidence.append(dict(node=name, cases=sorted(item.case for item in active),
                             overlaps=ledger.overlaps(name, minute)))
    return sorted(evidence, key=lambda item: item['node'])
