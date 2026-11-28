from dataclasses import asdict

from .candidates import evaluate
from .capacity import NodeCapacity
from .pods import request


class Planner:
    """Deterministic placement alternatives for one wave.

    Replicas are placed most-constrained first, then largest requests. Each
    replica tries eligible nodes in a fixed order: home zone first, then the
    tightest free resources, then node name. Every choice records its score
    and the equally scored alternatives so archived evidence explains ties.
    """

    def __init__(self, snapshot, branch, moving, reserves):
        self.nodes = snapshot.by('nodes')
        self.volumes = snapshot.by('volumes')
        self.workloads = snapshot.by('workloads')
        self.branch = branch
        self.capacity = NodeCapacity(self.nodes, branch.replicas.values(), reserves)

        def options(replica):
            return [evaluate(replica.pod, node, branch, self.volumes, self.capacity)
                    for node in self.nodes.values()]

        def pod_order(item):
            key, replica = item
            need = request(replica.pod)
            return (sum(row['eligible'] for row in options(replica)), -need.memory, -need.cpu, key)

        self.ordered = sorted(moving.items(), key=pod_order)

    def preferred(self, pod):
        return self.workloads[f'{pod["namespace"]}/{pod["owner"]}'].get('zone')

    def score(self, node, preferred):
        free = self.capacity.available(node['name'])
        sacrifice = 0 if preferred is None or node['zone'] == preferred else 1
        return (sacrifice, free.memory, free.cpu, free.slots)

    def fits(self, pod):
        preferred = self.preferred(pod)
        rows = [(self.score(node, preferred), node['name']) for node in self.nodes.values()
                if evaluate(pod, node, self.branch, self.volumes, self.capacity)['eligible']]
        return sorted(rows, key=lambda row: (row[0], row[1]))

    def placements(self):
        """Yield (sacrifices, decisions, headroom) in deterministic cheapest-first order."""
        def dfs(index):
            if index == len(self.ordered):
                yield 0, []
                return
            key, replica = self.ordered[index]
            pod = replica.pod
            need = request(pod)
            rows = self.fits(pod)
            for score, name in rows:
                tied = [other for other_score, other in rows if other_score == score and other != name]
                record = dict(sacrifice=score[0], free_memory=score[1], free_cpu=score[2],
                              free_slots=score[3])
                self.capacity.consume(name, need)
                for rest_cost, rest in dfs(index + 1):
                    yield score[0] + rest_cost, [(key, name, record, tied)] + rest
                self.capacity.release(name, need)

        for cost, decisions in dfs(0):
            yield cost, decisions, self.headroom()

    def headroom(self):
        return {name: asdict(self.capacity.available(name)) for name in self.nodes}

    def diagnose(self):
        """Greedy cheapest-first attempt; evidence for the first unplaceable replica."""
        attempted = []
        for key, replica in self.ordered:
            pod = replica.pod
            rows = [evaluate(pod, node, self.branch, self.volumes, self.capacity)
                    for node in self.nodes.values()]
            preferred = self.preferred(pod)
            fits = [(self.score(node, preferred), node['name'])
                    for node, row in zip(self.nodes.values(), rows) if row['eligible']]
            if not fits:
                return attempted, key, rows
            _, name = min(fits, key=lambda row: (row[0], row[1]))
            self.capacity.consume(name, request(pod))
            workload = self.workloads[f'{pod["namespace"]}/{pod["owner"]}']
            replacement = replica.replace_on(name, self.branch.minute, workload['warmup'])
            attempted.append(dict(pod=key, from_node=replica.node, to_node=name,
                                  generation=replacement.generation, ready_at=replacement.ready_at))
        return attempted, None, []
