"""Minimal storage-authorization suggestions for volume-blocked placements.

One change is a ``(volume, zone)`` grant: permit that volume in that zone.  A
suggestion is only reported after the real placement routine has accepted it,
so the operator can replay the same plan with ``storage.grants`` to verify it.
"""
from itertools import combinations

from .candidates import evaluate
from .capacity import NodeCapacity
from .placement import assign, prepare
from .snapshot import Snapshot

MAX_CHANGES = 4
MAX_OPTIONS = 6
MAX_TRIALS = 2_000
MAX_NODES = 24

# Reasons a volume grant can never remove. Capacity is included: the branch is
# already measured with every moving replica withdrawn, so free room there is
# the most this wave can ever have.
HARD = ('node_offline', 'node_closed', 'node_selector', 'taints', 'resources')


def scoped(pod, name):
    return f'{pod["namespace"]}/{name}'


def _pairs(changes):
    return [dict(volume=volume, zone=zone) for volume, zone in changes]


def _rows(moving, nodes, branch, volumes, capacity):
    return {key: {name: evaluate(replica.pod, node, branch, volumes, capacity)
                  for name, node in nodes.items()}
            for key, replica in moving.items()}


def _hard(row):
    return [reason for reason in row['reasons'] if reason['code'] in HARD]


def apply_grants(snapshot, grants):
    """Return the snapshot as if the given volume-zone grants were issued."""
    if not grants:
        return snapshot
    volumes = snapshot.by('volumes')
    for grant in grants:
        record = volumes[grant['volume']]
        volumes[grant['volume']] = dict(record, zones=sorted(set(record['zones']) | {grant['zone']}))
    data = dict(snapshot.data, volumes=sorted(volumes.values(),
                                              key=lambda record: scoped(record, record['name'])))
    return Snapshot(data)


def implicated(rows, focus=None, observed=None):
    """True when a volume grant could matter for the blocked pod.

    ``observed`` are the candidate rows the real placement attempt stopped on;
    they include capacity already used by replicas placed earlier in the wave,
    so they are the honest picture for ``focus``.  Other replicas are judged
    from their own optimistic ``rows``, since an early pod consuming capacity
    can make a later volume-blocked pod look merely resource-short.
    """
    for key, pod_rows in rows.items():
        if focus is not None and key != focus:
            continue
        candidates = observed if (observed is not None and key == focus) else pod_rows.values()
        if any(row['eligible'] for row in candidates):
            continue
        if any(reason['code'] == 'volume_zone' for row in candidates for reason in row['reasons']):
            return True
    return False


def _reachable(row, nodes, zone):
    return any(node['zone'] == zone for name, node in nodes.items() if not _hard(row[name]))


def _eligible(replica, nodes, branch, volumes, capacity):
    return {name for name, node in nodes.items()
            if evaluate(replica.pod, node, branch, volumes, capacity)['eligible']}


def _dependents(changes, snapshot, state, targets, moving, reserves):
    """Per change, the pods whose reachable nodes depend on that grant.

    A volume shared by several pods therefore names every pod it unlocks on the
    single change, which is what makes one grant cheaper than per-pod requests.
    """
    nodes = snapshot.by('nodes')
    branch = prepare(state, targets, moving)
    capacity = NodeCapacity(nodes, branch.replicas.values(), reserves)

    def reach(grants):
        granted = apply_grants(snapshot, [dict(volume=v, zone=z) for v, z in grants])
        granted_volumes = granted.by('volumes')
        return {key: _eligible(replica, nodes, branch, granted_volumes, capacity)
                for key, replica in moving.items()}

    full = reach(changes)
    detail = []
    for volume, zone in changes:
        without = reach([pair for pair in changes if pair != (volume, zone)])
        detail.append(dict(
            volume=volume, zone=zone,
            pods=sorted(key for key in moving
                        if volume in {scoped(moving[key].pod, name) for name in moving[key].pod['volumes']}
                        and full[key] != without[key])))
    return detail


def _option(changes, moves, applied, dependents):
    return dict(
        changes=dependents,
        authorizations=[dict(volume=v, zone=z) for v, z in sorted(
            {(grant['volume'], grant['zone']) for grant in applied} | set(changes))],
        targets=sorted({move['to_node'] for move in moves}),
        unlocked=[move['pod'] for move in moves],
        moves=moves)


def _unreachable(moving, nodes, rows, targets, blocked):
    """Nodes and pods a volume grant can never help, for the blocked pods only.

    ``blocked`` are the replicas worth explaining: those the placer stopped on
    or that cannot reach any node at all.  Nodes this wave deliberately closes
    are left out, since being closed is why the wave exists.  ``pods`` lists
    replicas with no possible node anywhere, which no grant can rescue.
    """
    pods = sorted(key for key in blocked
                  if not any(not _hard(row) for row in rows[key].values()))
    detail, total = [], 0
    for name in sorted(nodes):
        if name in targets:
            continue
        affected = sorted(key for key in blocked if _hard(rows[key][name]))
        if not affected:
            continue
        total += 1
        if len(detail) >= MAX_NODES:
            continue
        reasons, seen = [], set()
        for key in affected:
            for reason in _hard(rows[key][name]):
                marker = repr(sorted(reason.items()))
                if marker not in seen:
                    seen.add(marker)
                    reasons.append(reason)
        detail.append(dict(node=name, zone=nodes[name]['zone'], pods=affected, reasons=reasons))
    return dict(pods=pods, nodes=detail, total_nodes=total, truncated=total > len(detail))


def advise(snapshot, state, targets, moving, reserves, applied=(), focus=None, observed=None):
    """Return the least volume grants that let every moving replica place.

    ``snapshot`` may already carry ``applied`` grants.  Combinations are tried
    in increasing size, and each is accepted only after a real placement trial,
    so ``recommended`` lands this wave exactly as a replay with its
    ``authorizations`` would.  ``observed`` are the failure rows the placer
    stopped on; they keep advice from appearing on purely non-volume failures.
    """
    if not any(replica.pod['volumes'] for replica in moving.values()):
        return None

    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    base = prepare(state, targets, moving)
    capacity = NodeCapacity(nodes, base.replicas.values(), reserves)
    rows = _rows(moving, nodes, base, volumes, capacity)
    if not implicated(rows, focus, observed):
        return None
    blocked = sorted(key for key, pod_rows in rows.items()
                     if not any(not _hard(row) for row in pod_rows.values()))
    if focus is not None:
        blocked = sorted(set(blocked) | {focus})

    zones = sorted({node['zone'] for node in nodes.values()})
    universe = sorted({(scoped(replica.pod, name), zone)
                       for key, replica in moving.items()
                       for zone in zones
                       if _reachable(rows[key], nodes, zone)
                       for name in replica.pod['volumes']
                       if zone not in volumes[scoped(replica.pod, name)]['zones']})
    # Grants that are already in force are a fixed part of every option, not a
    # search dimension, so they can never be "removed" by a combination.
    granted = {(grant['volume'], grant['zone']) for grant in applied}
    universe = [pair for pair in universe if pair not in granted]

    # Every zone a grant can add is already a real zone, and every volume a pod
    # references is already allowed somewhere; granting all of ``universe`` is
    # therefore the most any relaxation can achieve.  If that still fails, no
    # combination will work, so report that without spending the trial budget.
    everything = apply_grants(snapshot, _pairs(universe))
    _, worst = assign(everything, prepare(state, targets, moving), moving, reserves)
    reachable = worst is None

    def trial(changes):
        return assign(apply_grants(snapshot, _pairs(changes)),
                      prepare(state, targets, moving), moving, reserves)

    options, considered = [], 0
    minimal, truncated, capped = None, False, False
    width_limit = min(MAX_CHANGES, len(universe)) if reachable else 0
    for width in range(1, width_limit + 1):
        for changes in combinations(universe, width):
            if considered >= MAX_TRIALS:
                truncated = True
                break
            considered += 1
            moves, blocker = trial(changes)
            if blocker is not None:
                continue
            dependents = _dependents(changes, snapshot, state, targets, moving, reserves)
            options.append(_option(changes, moves, applied, dependents))
            if len(options) >= MAX_OPTIONS:
                capped = True
                break
        if options:
            minimal = width
            break
        if truncated:
            break

    # Show alternatives that land on different nodes first, so the operator
    # sees genuinely different ways to complete the wave, not near-duplicates.
    head = options[0] if options else None
    rest = options[1:]
    if head:
        head_targets = set(head['targets'])
        rest.sort(key=lambda option: (set(option['targets']) <= head_targets,
                                      option['targets'], option['authorizations']))
    ordered = ([head] + rest) if head else []

    complete = not truncated
    return dict(
        policy=dict(max_changes=MAX_CHANGES, max_alternatives=MAX_OPTIONS - 1, considered=considered,
                    complete=complete, truncated=truncated, capped=capped, candidates=len(universe)),
        minimal_changes=minimal,
        recommended=ordered[0] if ordered else None,
        alternatives=ordered[1:],
        unreachable=_unreachable(moving, nodes, rows, targets, blocked))
