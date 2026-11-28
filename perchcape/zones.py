from .budget_policy import matches
from .candidates import evaluate
from .capacity import NodeCapacity
from .identity import scoped


def enabled(budgets):
    return any('zone_min_available' in budget for budget in budgets)


def rows(budget, selected, state, evicted, nodes):
    floor = budget['zone_min_available']
    grouped = {}
    for key, replica in selected.items():
        grouped.setdefault(nodes[replica.node]['zone'], {})[key] = replica
    result = []
    for zone in sorted(grouped):
        members = grouped[zone]
        ready = sorted(key for key, replica in members.items() if state.is_ready(replica))
        lost = sorted(set(ready).intersection(evicted))
        after = len(ready) - len(lost)
        result.append(dict(zone=zone, ready=len(ready), lost=lost, after=after, floor=floor,
                           met=after >= floor, allowed=not lost or after >= floor))
    return result


def failures(snapshot, state, targets, moving, reserves, rows, nodes):
    budgets = {scoped(budget): budget for budget in snapshot.data['budgets']}
    for row in rows:
        if row['allowed'] or 'zones' not in row:
            continue
        budget = budgets[row['budget']]
        selected = {key: replica for key, replica in state.replicas.items() if matches(budget, replica.pod)}
        for entry in row['zones']:
            if not entry['allowed']:
                entry.update(classify(snapshot, state, targets, moving, reserves, selected, entry['zone'], nodes))


def classify(snapshot, state, targets, moving, reserves, selected, zone, nodes):
    # Stand-ins still warming up recover the zone on their own: a temporary gap.
    warming = sorted(key for key, replica in selected.items()
                     if key not in moving and nodes[replica.node]['zone'] == zone
                     and replica.node not in state.offline
                     and replica.ready_at is not None and replica.ready_at > state.minute)
    if warming:
        return dict(gap='temporary', warming=warming)
    branch = state.branch(targets)
    for key in moving:
        del branch.replicas[key]
    capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)
    volumes = snapshot.by('volumes')
    landing = set()
    for key, replica in selected.items():
        if key not in moving or not state.is_ready(replica) or nodes[replica.node]['zone'] != zone:
            continue
        for node in nodes.values():
            if node['zone'] != zone:
                continue
            reasons = evaluate(replica.pod, node, branch, volumes, capacity)['reasons']
            # Resource-only deficits are transient; any other reason means incompatible.
            if all(reason['code'] == 'resources' for reason in reasons):
                landing.add(node['name'])
    if landing:
        return dict(gap='temporary', landing=sorted(landing))
    return dict(gap='persistent')


def landings(budgets, rows, replicas, moves, nodes):
    known = {scoped(budget): budget for budget in budgets}
    for move in moves:
        move['from_zone'] = nodes[move['from_node']]['zone']
        move['to_zone'] = nodes[move['to_node']]['zone']
    for row in rows:
        if 'zones' not in row:
            continue
        budget = known[row['budget']]
        for entry in row['zones']:
            incoming = [dict(pod=move['pod'], ready_at=move['ready_at']) for move in moves
                        if move['to_zone'] == entry['zone'] and matches(budget, replicas[move['pod']].pod)]
            if incoming:
                entry['incoming'] = incoming
