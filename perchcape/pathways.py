from .errors import InputError
from .fields import array, identity, obj, text, texts
from .identity import read_scope, scoped


MODES = ('all', 'any')


def read(raw):
    data = obj(raw, '服务路径')
    scope = read_scope(data)
    caller = identity(data.get('caller'), '路径调用方')
    links_raw = obj(data.get('zone_links', {}), '跨区访问限制')
    zone_links = {}
    for zone, targets in links_raw.items():
        name = text(zone, '访问限制区')
        reachable = texts(targets, f'{name} 可访问区')
        if not reachable:
            raise InputError(f'{name} 的可访问区不能为空')
        zone_links[name] = reachable
    dependencies = []
    for entry in array(data.get('dependencies'), '路径依赖'):
        dep = obj(entry, '路径依赖')
        mode = text(dep.get('mode', 'all'), '依赖模式')
        if mode not in MODES:
            raise InputError('依赖模式必须是 all 或 any')
        workloads = texts(dep.get('workloads'), '依赖工作负载')
        if not workloads:
            raise InputError('路径依赖至少声明一个工作负载')
        if len(workloads) > 16:
            raise InputError('单条依赖的备用工作负载不能超过 16 个')
        dependencies.append(dict(mode=mode, workloads=workloads))
    if not dependencies or len(dependencies) > 16:
        raise InputError('请为服务路径声明 1–16 条依赖')
    return scope | dict(caller=caller, zone_links=zone_links, dependencies=dependencies)


def _is_ready(replica, state, minute):
    return replica.node not in state.offline and replica.ready_at is not None and replica.ready_at <= minute


def _owner_key(replica):
    return f'{replica.pod["namespace"]}/{replica.pod["owner"]}'


def evaluate(snapshot, state, minute=None):
    """Return per-path reachability evidence for every zone hosting a caller replica."""
    if minute is None:
        minute = state.minute
    node_zone = {name: node['zone'] for name, node in snapshot.by('nodes').items()}
    rows = []
    for path in snapshot.data['paths']:
        namespace = path['namespace']
        caller_replicas = [replica for replica in state.replicas.values()
                           if replica.pod['namespace'] == namespace
                           and replica.pod['owner'] == path['caller']]
        zones = sorted({node_zone[replica.node] for replica in caller_replicas})
        zone_rows = []
        for zone in zones:
            caller_ready = any(node_zone[replica.node] == zone and _is_ready(replica, state, minute)
                               for replica in caller_replicas)
            reachable_zones = path['zone_links'].get(zone)
            dependency_rows = []
            for dep in path['dependencies']:
                alternatives = []
                for name in dep['workloads']:
                    workload = f'{namespace}/{name}'
                    ready_pods = sorted(key for key, replica in state.replicas.items()
                                        if _owner_key(replica) == workload
                                        and _is_ready(replica, state, minute))
                    if reachable_zones is None:
                        reachable = ready_pods
                        unreachable = []
                    else:
                        reachable = sorted(key for key in ready_pods
                                           if node_zone[state.replicas[key].node] in reachable_zones)
                        unreachable = sorted(key for key in ready_pods if key not in reachable)
                    alternatives.append(dict(workload=workload, ready=ready_pods,
                                             reachable=reachable, unreachable=unreachable))
                starved = [item for item in alternatives if not item['reachable'] and item['ready']]
                cold = [item for item in alternatives if not item['ready']]
                if dep['mode'] == 'all':
                    satisfied = all(item['reachable'] for item in alternatives)
                else:
                    satisfied = any(item['reachable'] for item in alternatives)
                if satisfied:
                    reason = None
                elif starved:
                    reason = 'zone_blocked'
                else:
                    reason = 'no_ready'
                dependency_rows.append(dict(mode=dep['mode'], satisfied=satisfied, reason=reason,
                                            workloads=alternatives))
            zone_ok = caller_ready and all(row['satisfied'] for row in dependency_rows)
            zone_rows.append(dict(zone=zone, status='available' if zone_ok else 'broken',
                                  caller_ready=caller_ready, dependencies=dependency_rows))
        if zone_rows and all(row['status'] == 'available' for row in zone_rows):
            status = 'available'
        elif any(row['status'] == 'available' for row in zone_rows):
            status = 'degraded'
        else:
            status = 'broken'
        rows.append(dict(path=scoped(path), minute=minute, status=status, zones=zone_rows))
    return sorted(rows, key=lambda row: row['path'])


def _signature(rows):
    return tuple((row['path'], row['status'],
                  tuple(sorted(zone['zone'] for zone in row['zones'] if zone['status'] == 'broken')))
                 for row in rows)


def compress(timeline):
    """Keep the baseline and every wave evaluation point; keep recovery points only on change."""
    trace = []
    previous = None
    seen = set()
    for point in timeline:
        signature = _signature(point['paths'])
        if point['wave'] != 0 or signature != previous:
            marker = (point['minute'], point['wave'])
            if marker in seen:
                previous = signature
                continue
            seen.add(marker)
            trace.append(dict(minute=point['minute'], wave=point['wave'],
                              paths=[dict(path=path, status=status, failed_zones=list(failed))
                                     for path, status, failed in signature]))
            previous = signature
    return trace


def summarize(timeline):
    """Derive first break, first wave-induced break and full healing from the zone-level timeline."""
    summaries = {}
    for point in timeline:
        for row in point['paths']:
            entry = summaries.setdefault(row['path'],
                                         dict(path=row['path'], status=row['status'],
                                              first_break=None, wave_break=None, healed_at=None))
            entry['status'] = row['status']
            failed_zones = sorted(zone['zone'] for zone in row['zones'] if zone['status'] != 'available')
            if row['status'] != 'available' and entry['first_break'] is None:
                entry['first_break'] = dict(minute=point['minute'], wave=point['wave'],
                                            failed_zones=failed_zones)
            if point['wave'] and row['status'] != 'available' and entry['wave_break'] is None:
                entry['wave_break'] = dict(minute=point['minute'], wave=point['wave'],
                                           failed_zones=failed_zones)
            if row['status'] == 'available' and entry['first_break'] is not None \
                    and entry['healed_at'] is None:
                entry['healed_at'] = point['minute']
    return sorted(summaries.values(), key=lambda entry: entry['path'])
