"""Merge two independent snapshots into one shared-pool rehearsal view.

Every source-specific object is qualified with its source alias so same-named
workloads, budgets, pods and volumes from either side stay valid and never
overwrite each other. Objects that are provably the same physical thing — a
node UID present in both snapshots, or a volume storage handle — are unified
or reconciled instead, so shared pool capacity is counted once and the volume
compatibility check keeps the distinction between shared storage and mere
name collisions.
"""
from .errors import InputError
from .fields import array, obj, text
from .identity import scoped


def read_alias(value, position):
    if value is None:
        return ('left', 'right')[position]
    alias = text(value, '来源别名')
    if len(alias) > 40 or '/' in alias or ':' in alias:
        raise InputError('来源别名须为 1–40 字符且不能含有 / 或 :')
    return alias


def read_sources(raw):
    entries = array(raw, '合并来源')
    if len(entries) != 2:
        raise InputError('合并预演需要正好两个来源快照')
    sources = []
    for position, entry in enumerate(entries):
        data = obj(entry, '合并来源')
        sources.append((read_alias(data.get('alias'), position),
                        text(data.get('snapshot'), '来源快照摘要')))
    if len({alias for alias, _ in sources}) != 2:
        raise InputError('两个来源不能使用同一别名')
    if len({key for _, key in sources}) != 2:
        raise InputError('两个来源不能使用同一快照')
    return sources


def reconcile_node(members):
    (alias_a, node_a), (alias_b, node_b) = members
    if node_a['name'] != node_b['name']:
        raise InputError(f'节点 UID {node_a["uid"]} 在两个来源中的名称不同')
    if node_a['zone'] != node_b['zone']:
        raise InputError(f'共享节点 {node_a["name"]} 在两个来源中的所属区不一致')
    merged = dict(node_a)
    merged['capacity'] = {kind: min(node_a['capacity'][kind], node_b['capacity'][kind])
                          for kind in ('cpu', 'memory', 'slots')}
    merged['schedulable'] = node_a['schedulable'] and node_b['schedulable']
    merged['taints'] = sorted(set(node_a['taints']) | set(node_b['taints']))
    merged['labels'] = {key: value for key, value in node_a['labels'].items()
                        if node_b['labels'].get(key) == value}
    diff = {field: {alias_a: node_a[field], alias_b: node_b[field]}
            for field in ('capacity', 'schedulable', 'taints', 'labels')
            if node_a[field] != node_b[field]}
    conflict = None
    if diff:
        conflict = {'node': node_a['name'], 'uid': node_a['uid'], 'fields': diff,
                    'reconciled': {field: merged[field] for field in diff}}
    return merged, conflict


def merge_nodes(sources, report):
    groups = {}
    for alias, snap in sources:
        for node in snap.data['nodes']:
            groups.setdefault(node['uid'], []).append((alias, node))
    names = {}
    emitted = []
    claimed = {}
    for uid in sorted(groups):
        members = groups[uid]
        if len(members) == 1:
            alias, node = members[0]
            qualified = f'{alias}:{node["name"]}'
            names[(alias, node['name'])] = qualified
            emitted.append(dict(node, name=qualified))
            report['nodes']['qualified'].append(
                {'source': alias, 'node': node['name'], 'qualified': qualified})
            claimed.setdefault(node['name'], []).append({'source': alias, 'uid': uid})
            continue
        node, conflict = reconcile_node(members)
        for alias, _ in members:
            names[(alias, node['name'])] = node['name']
            claimed.setdefault(node['name'], []).append({'source': alias, 'uid': uid})
        emitted.append(node)
        report['nodes']['shared'].append(
            {'node': node['name'], 'uid': uid, 'sources': [alias for alias, _ in members]})
        if conflict:
            report['nodes']['spec_conflicts'].append(conflict)
    for name, claims in sorted(claimed.items()):
        if len({claim['uid'] for claim in claims}) > 1:
            report['nodes']['name_collisions'].append({'node': name, 'claims': claims})
    return emitted, names


def merge_pods(sources, node_names, report):
    groups = {}
    for alias, snap in sources:
        for pod in snap.data['pods']:
            groups.setdefault(pod['uid'], []).append((alias, pod))
    emitted = []
    claimed = {}
    for uid in sorted(groups):
        members = groups[uid]
        if len(members) == 1:
            alias, pod = members[0]
            emitted.append(dict(pod, namespace=f'{alias}:{pod["namespace"]}',
                                node=node_names[(alias, pod['node'])]))
            claimed.setdefault(scoped(pod), []).append({'source': alias, 'uid': uid})
            continue
        (alias_a, pod_a), (alias_b, pod_b) = members
        if pod_a != pod_b:
            raise InputError(f'Pod UID {uid} 在两个来源中的内容不一致')
        if pod_a['owner'] is not None:
            raise InputError(f'共享 Pod {scoped(pod_a)} 不能是托管副本')
        if pod_a['volumes']:
            raise InputError(f'共享 Pod {scoped(pod_a)} 暂不支持引用卷')
        node = node_names[(alias_a, pod_a['node'])]
        if node != node_names[(alias_b, pod_b['node'])]:
            raise InputError(f'共享 Pod {scoped(pod_a)} 所在节点在两个来源中的身份不同')
        emitted.append(dict(pod_a, node=node))
        report['pods']['shared'].append(
            {'pod': scoped(pod_a), 'uid': uid, 'sources': [alias_a, alias_b]})
        for alias in (alias_a, alias_b):
            claimed.setdefault(scoped(pod_a), []).append({'source': alias, 'uid': uid})
    for key, claims in sorted(claimed.items()):
        if len({claim['uid'] for claim in claims}) > 1:
            report['pods']['name_collisions'].append({'pod': key, 'claims': claims})
    return emitted


def merge_scoped(sources, kind, singular, report):
    emitted = []
    claimed = {}
    for alias, snap in sources:
        for item in snap.data[kind]:
            emitted.append(dict(item, namespace=f'{alias}:{item["namespace"]}'))
            claimed.setdefault(scoped(item), set()).add(alias)
    for key, aliases in sorted(claimed.items()):
        if len(aliases) > 1:
            report[kind]['name_collisions'].append({singular: key, 'sources': sorted(aliases)})
    return emitted


def merge_volumes(sources, report):
    emitted = {}
    storage_groups = {}
    claimed = {}
    for alias, snap in sources:
        for volume in snap.data['volumes']:
            key = f'{alias}:{scoped(volume)}'
            emitted[key] = dict(volume, namespace=f'{alias}:{volume["namespace"]}')
            claimed.setdefault(scoped(volume), {})[alias] = volume.get('storage')
            if 'storage' in volume:
                storage_groups.setdefault(volume['storage'], []).append((alias, volume))
    for handle in sorted(storage_groups):
        members = storage_groups[handle]
        if len({alias for alias, _ in members}) < 2:
            continue
        zones = sorted(set.intersection(*(set(volume['zones']) for _, volume in members)))
        if not zones:
            raise InputError(f'共享存储 {handle} 在两个来源中的允许区没有交集')
        participants = []
        by_source = {}
        for alias, volume in members:
            by_source[alias] = volume['zones']
            participants.append({'source': alias, 'volume': scoped(volume), 'zones': volume['zones']})
            emitted[f'{alias}:{scoped(volume)}']['zones'] = zones
        report['volumes']['shared_storage'].append(
            {'storage': handle, 'reconciled_zones': zones,
             'volumes': sorted(participants, key=lambda item: (item['source'], item['volume']))})
        if len({tuple(volume['zones']) for _, volume in members}) > 1:
            report['volumes']['zone_conflicts'].append(
                {'storage': handle, 'zones': by_source, 'reconciled': zones})
    for key, by_source in sorted(claimed.items()):
        if len(by_source) < 2:
            continue
        handles = set(by_source.values())
        relation = 'shared_storage' if len(handles) == 1 and None not in handles else 'distinct'
        report['volumes']['name_collisions'].append(
            {'volume': key, 'relation': relation, 'sources': sorted(by_source),
             'storages': dict(sorted(by_source.items()))})
    return list(emitted.values())


def build(sources):
    report = {'sources': [{'alias': alias, 'snapshot': snap.id, 'label': snap.data['label']}
                          for alias, snap in sources],
              'nodes': {'shared': [], 'qualified': [], 'name_collisions': [], 'spec_conflicts': []},
              'pods': {'shared': [], 'name_collisions': []},
              'workloads': {'name_collisions': []},
              'budgets': {'name_collisions': []},
              'volumes': {'shared_storage': [], 'zone_conflicts': [], 'name_collisions': []}}
    nodes, node_names = merge_nodes(sources, report)
    merged = {'schema': 1, 'label': '合并 · ' + '+'.join(alias for alias, _ in sources),
              'nodes': nodes,
              'workloads': merge_scoped(sources, 'workloads', 'workload', report),
              'pods': merge_pods(sources, node_names, report),
              'volumes': merge_volumes(sources, report),
              'budgets': merge_scoped(sources, 'budgets', 'budget', report)}
    return merged, report
