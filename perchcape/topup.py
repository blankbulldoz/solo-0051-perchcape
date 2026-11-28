from copy import copy
from dataclasses import replace

from .candidates import evaluate
from .capacity import NodeCapacity
from .placement import assign
from .pods import request
from .resources import Resources
from .snapshot import Snapshot

DIMENSIONS = ('cpu', 'memory', 'slots')
MAX_STEPS = 200_000
MAX_VECTORS = 2_000


def covers(smaller, bigger):
    keys = set(smaller) | set(bigger)
    return all(smaller.get(key, 0) <= bigger.get(key, 0) for key in keys)


def bumped(data, topup, label=None):
    nodes = []
    for node in data['nodes']:
        extra = topup.get(node['name'])
        if extra:
            capacity = {kind: node['capacity'][kind] + extra.get(kind, 0) for kind in DIMENSIONS}
            node = node | {'capacity': capacity}
        nodes.append(node)
    data = data | {'nodes': nodes}
    return data if label is None else data | {'label': label}


def suggest(snapshot, state, targets, moving, reserves, headroom, budget_blocked):
    """List mutually non-dominated capacity top-ups that let the blocked wave place.

    Every returned plan is verified by re-running the deterministic placement with
    the bumped capacities, so the attached adjusted snapshot replays independently.
    """
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    base = state.branch(targets)
    for key in moving:
        del base.replicas[key]
    usage = NodeCapacity(nodes, base.replicas.values(), reserves)
    result = dict(limits=headroom, budget_blocked=budget_blocked, truncated=False, plans=[])

    # Hard constraints (zones, selectors, taints, closed nodes) never yield to capacity.
    domains = {}
    stuck = []
    for key in sorted(moving):
        domain = []
        rows = []
        for node in nodes.values():
            reasons = [reason for reason in evaluate(moving[key].pod, node, base, volumes, usage)['reasons']
                       if reason['code'] != 'resources']
            if reasons:
                rows.append(dict(node=node['name'], reasons=reasons))
            else:
                domain.append(node['name'])
        if not domain:
            stuck.append(dict(pod=key, candidates=rows))
        domains[key] = domain
    if stuck:
        return result | dict(status='hard_zone', stuck=stuck)

    need = {key: request(moving[key].pod) for key in moving}
    order = sorted(moving, key=lambda key: (len(domains[key]), key))
    ceiling = {name: usage.available(name) + Resources(**headroom.get(name, {})) for name in nodes}
    vectors = set()
    steps = 0
    truncated = False

    # Enumerate assignments within the headroom ceiling; each contributes the
    # tightest top-up vector that would fit its pods node by node.
    def walk(index, remaining):
        nonlocal steps, truncated
        if truncated:
            return
        steps += 1
        if steps > MAX_STEPS:
            truncated = True
            return
        if index == len(order):
            tight = {}
            for name in nodes:
                spent = ceiling[name] - remaining[name]
                free = usage.available(name)
                for kind in DIMENSIONS:
                    value = getattr(spent, kind) - getattr(free, kind)
                    if value > 0:
                        tight[(name, kind)] = value
            vectors.add(tuple(sorted(tight.items())))
            return
        key = order[index]
        want = need[key]
        for name in domains[key]:
            free = remaining[name]
            if free.cpu >= want.cpu and free.memory >= want.memory and free.slots >= want.slots:
                remaining[name] = free - want
                walk(index + 1, remaining)
                remaining[name] = free

    walk(0, dict(ceiling))

    ranked = sorted((dict(vector) for vector in vectors),
                    key=lambda tight: (sum(tight.values()), sorted(tight.items())))
    if len(ranked) > MAX_VECTORS:
        ranked = ranked[:MAX_VECTORS]
        truncated = True
    result['truncated'] = truncated

    # Smaller vectors first; anything covered by a verified plan is dominated.
    feasible = []
    for tight in ranked:
        if any(covers(done, tight) for done, _, _ in feasible):
            continue
        topup = {}
        for (name, kind), value in tight.items():
            topup.setdefault(name, {})[kind] = value
        adjusted = Snapshot(bumped(snapshot.data, topup))
        branch = replace(base, replicas=copy(base.replicas))
        moves, blocker = assign(adjusted, branch, moving, reserves)
        if blocker is None:
            feasible.append((tight, topup, moves))

    plans = []
    for index, (tight, topup, moves) in enumerate(feasible, start=1):
        label = f"{snapshot.data['label']} · 补量方案 {index}"
        adjusted = Snapshot(bumped(snapshot.data, topup, label))
        plans.append(dict(topup=topup, moves=moves, snapshot=dict(id=adjusted.id, **adjusted.data)))
    return result | dict(status='ok' if plans else 'insufficient', plans=plans)
