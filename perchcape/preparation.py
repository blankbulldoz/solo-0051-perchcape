"""窗口内的卷复制准备单：编排复制顺序，给出逐波可用性与受限归因。"""
from dataclasses import replace

from . import RULESET, scenario
from .availability import check
from .errors import InputError
from .fields import array, integer, obj, text, texts
from .identity import read_scoped, scoped
from .nodes import selector_matches
from .state import State
from .timeline import pending
from .wave import rehearse


def read_grants(raw, snapshot):
    items = array(raw, '卷复制许可')
    volumes = snapshot.by('volumes')
    seen = set()
    grants = []
    for item in items:
        entry = obj(item, '卷复制许可')
        volume = read_scoped(entry.get('volume'), '许可卷')
        if volume not in volumes:
            raise InputError(f'许可引用了未知卷 {volume}')
        zone = text(entry.get('zone'), '许可落区')
        ready_at = integer(entry.get('ready_at'), '许可就绪分钟', 0, 10_080)
        if (volume, zone) in seen:
            raise InputError(f'卷 {volume} 向 {zone} 的许可重复')
        seen.add((volume, zone))
        grants.append(dict(volume=volume, zone=zone, ready_at=ready_at))
    return sorted(grants, key=lambda grant: (grant['ready_at'], grant['volume'], grant['zone']))


def read_replication(raw, snapshot):
    data = obj(raw, '复制方案')
    volumes = snapshot.by('volumes')
    declared = {}
    for item in array(data.get('volumes'), '可复制卷'):
        entry = obj(item, '可复制卷')
        key = read_scoped(entry.get('volume'), '可复制卷')
        if key not in volumes:
            raise InputError(f'复制方案引用了未知卷 {key}')
        if key in declared:
            raise InputError(f'卷 {key} 重复声明复制方案')
        zones = texts(entry.get('zones'), '可复制目标区')
        if not zones:
            raise InputError(f'卷 {key} 至少需要一个可复制目标区')
        overlap = sorted(set(zones) & set(volumes[key]['zones']))
        if overlap:
            raise InputError(f'卷 {key} 的目标区 {", ".join(overlap)} 已在许可中')
        declared[key] = dict(zones=zones, minutes=integer(entry.get('minutes'), '复制时长', 1, 10_080))
    slots = {}
    for zone, count in sorted(obj(data.get('slots'), '区并发上限').items()):
        slots[text(zone, '区并发上限')] = integer(count, '区并发上限', 1, 64)
    existing = []
    seen = set()
    for item in array(data.get('existing', []), '已有复制任务'):
        entry = obj(item, '已有复制任务')
        key = read_scoped(entry.get('volume'), '已有复制任务')
        if key not in volumes:
            raise InputError(f'已有复制任务引用了未知卷 {key}')
        zone = text(entry.get('zone'), '已有任务目标区')
        if zone in volumes[key]['zones']:
            raise InputError(f'卷 {key} 的已有任务目标区 {zone} 已在许可中')
        if (key, zone) in seen:
            raise InputError(f'卷 {key} 向 {zone} 的已有复制任务重复')
        seen.add((key, zone))
        existing.append(dict(volume=key, zone=zone,
                             remaining=integer(entry.get('remaining'), '已有任务剩余分钟', 0, 10_080)))
    needed = {zone for spec in declared.values() for zone in spec['zones']}
    needed |= {task['zone'] for task in existing}
    missing = sorted(needed - slots.keys())
    if missing:
        raise InputError(f'缺少区并发上限 {", ".join(missing)}')
    for zone in sorted({task['zone'] for task in existing}):
        if sum(task['zone'] == zone for task in existing) > slots[zone]:
            raise InputError(f'区 {zone} 的已有复制任务超过并发上限')
    existing.sort(key=lambda task: (task['remaining'], task['volume'], task['zone']))
    return dict(volumes=declared, slots=slots, existing=existing)


def read_inputs(raw, snapshot):
    data = obj(raw, '准备单请求')
    return dict(window=integer(data.get('window'), '复制窗口分钟', 1, 10_080),
                waves=scenario.read(data, snapshot),
                pressure=scenario.pressure(data.get('pressure', {}), snapshot),
                replication=read_replication(data.get('replication'), snapshot))


def candidate_zones(nodes, pod, drained, offline):
    zones = set()
    for node in nodes:
        if not node['schedulable'] or node['name'] in drained or node['name'] in offline:
            continue
        if not selector_matches(node['labels'], pod['node_selector']):
            continue
        if set(node['taints']) - set(pod['tolerations']):
            continue
        zones.add(node['zone'])
    return sorted(zones)


def find_demands(snapshot, waves, offline, declared):
    volumes = snapshot.by('volumes')
    pods_by_node = {}
    for pod in snapshot.data['pods']:
        if pod['mode'] == 'managed':
            pods_by_node.setdefault(pod['node'], []).append(pod)
    drained = set()
    demands = []
    for index, wave in enumerate(waves, start=1):
        drained |= set(wave['nodes'])
        for node in sorted(wave['nodes']):
            for pod in sorted(pods_by_node.get(node, []), key=scoped):
                attached = {f'{pod["namespace"]}/{name}' for name in pod['volumes']}
                zones = candidate_zones(snapshot.data['nodes'], pod, drained, offline)
                if any(all(zone in volumes[key]['zones'] for key in attached) for zone in zones):
                    continue
                options = []
                for zone in zones:
                    needed = sorted(key for key in attached if zone not in volumes[key]['zones'])
                    if all(zone in declared.get(key, {}).get('zones', ()) for key in needed):
                        options.append(dict(zone=zone, needed=needed))
                demands.append(dict(pod=scoped(pod), wave=index, options=options))
    return demands


def estimate(zone, needed, machines, grants, declared):
    free = list(machines[zone])
    ready = [grants[(volume, zone)] for volume in needed if (volume, zone) in grants]
    fresh = sorted(((declared[volume]['minutes'], volume) for volume in needed
                    if (volume, zone) not in grants), key=lambda item: (-item[0], item[1]))
    tasks = []
    for minutes, volume in fresh:
        slot = min(range(len(free)), key=lambda index: (free[index], index))
        start = free[slot]
        free[slot] = start + minutes
        tasks.append(dict(volume=volume, zone=zone, start=start, finish=start + minutes, slot=slot))
    return max(ready + [task['finish'] for task in tasks], default=0), tasks


def schedule(demands, declared, slots, existing, window, wave_minutes):
    machines = {zone: [0] * count for zone, count in slots.items()}
    grants = {}
    occupied = []
    for zone in sorted({task['zone'] for task in existing}):
        tasks = sorted((task for task in existing if task['zone'] == zone),
                       key=lambda task: (task['remaining'], task['volume']))
        for slot, task in enumerate(tasks):
            machines[zone][slot] = task['remaining']
            grants[(task['volume'], zone)] = task['remaining']
            occupied.append(dict(volume=task['volume'], zone=zone, finish=task['remaining'], slot=slot))
    order = []
    releases = {}
    for index in sorted({demand['wave'] for demand in demands}):
        queue = []
        for demand in demands:
            if demand['wave'] != index:
                continue
            if demand['options']:
                queue.append(demand)
            else:
                releases[demand['pod']] = dict(pod=demand['pod'], wave=index, zone=None, ready_at=None,
                                               status='unreleased', decided_by='zone', earliest=None)
        # 按整组放行时间编排：共享卷只复制一次，多卷 Pod 以最后一块卷为准，
        # 因此先做最短的复制不一定最早放行。
        while queue:
            best = None
            for demand in queue:
                for option in demand['options']:
                    finish, tasks = estimate(option['zone'], option['needed'], machines, grants, declared)
                    rank = (finish, len(tasks), demand['pod'], option['zone'])
                    if best is None or rank < best[0]:
                        best = (rank, demand, option, tasks)
            (finish, *_), demand, option, tasks = best
            if finish > window:
                releases[demand['pod']] = dict(pod=demand['pod'], wave=index, zone=None, ready_at=None,
                                               status='unreleased', decided_by='slots', earliest=finish)
                queue.remove(demand)
                continue
            for task in tasks:
                machines[option['zone']][task['slot']] = task['finish']
                grants[(task['volume'], option['zone'])] = task['finish']
                order.append(task)
            status = 'ready' if finish <= wave_minutes[index] else 'late'
            releases[demand['pod']] = dict(pod=demand['pod'], wave=index, zone=option['zone'],
                                           ready_at=finish, status=status,
                                           decided_by=None if status == 'ready' else 'slots', earliest=finish)
            queue.remove(demand)
    return grants, occupied, order, releases


def budget_earliest(snapshot, state, wave):
    moving = {key: replica for key, replica in state.replicas.items()
              if replica.node in wave['nodes'] and replica.pod['mode'] == 'managed'}
    budgets = snapshot.data['budgets']
    workloads = snapshot.by('workloads')
    minutes = sorted({replica.ready_at for replica in state.replicas.values()
                      if replica.ready_at is not None and replica.ready_at > state.minute})
    for minute in minutes:
        future = replace(state, minute=minute)
        if all(row['allowed'] for row in check(budgets, workloads, future, moving)):
            return minute
    return None


def attribute(snapshot, state, wave, result, releases, potential):
    blocker = result['blocker']
    if blocker['code'] == 'budget':
        return 'budget', budget_earliest(snapshot, state, wave)
    if blocker['code'] != 'no_placement':
        return None, None
    key = blocker['pod']
    entry = releases.get(key)
    if entry and entry['decided_by']:
        return entry['decided_by'], entry['earliest']
    namespace = key.split('/')[0]
    curable = False
    zone_bound = False
    for row in blocker.get('candidates', []):
        if row['eligible'] or any(reason['code'] != 'volume_zone' for reason in row['reasons']):
            continue
        needed = {(f'{namespace}/{name}', reason['zone'])
                  for reason in row['reasons'] for name in reason['volumes']}
        if needed <= potential:
            curable = True
        else:
            zone_bound = True
    if curable:
        return 'slots', entry['ready_at'] if entry else None
    if zone_bound:
        return 'zone', None
    return None, None


def strip_wave(entry):
    return {key: value for key, value in entry.items() if key != 'wave'}


def plan(snapshot, inputs):
    waves = inputs['waves']
    stress = inputs['pressure']
    replication = inputs['replication']
    window = inputs['window']
    declared = replication['volumes']
    wave_minutes = {}
    minute = 0
    for index, wave in enumerate(waves, start=1):
        minute += wave['wait']
        wave_minutes[index] = minute
    demands = find_demands(snapshot, waves, set(stress['offline']), declared)
    grants, occupied, order, releases = schedule(demands, declared, replication['slots'],
                                                 replication['existing'], window, wave_minutes)
    potential = set(grants)
    for key, spec in declared.items():
        potential |= {(key, zone) for zone in spec['zones']}
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    results = []
    blocked = False
    for index, wave in enumerate(waves, start=1):
        if blocked:
            result = wave | {'status': 'skipped', 'minute': None}
        else:
            state, result = rehearse(snapshot, state, wave, reserves, grants)
            if result['status'] == 'blocked':
                decided_by, earliest = attribute(snapshot, state, wave, result, releases, potential)
                result = result | dict(decided_by=decided_by, earliest=earliest)
            blocked = result['status'] == 'blocked'
        prepared = [strip_wave(releases[key]) for key in sorted(releases)
                    if releases[key]['wave'] == index and releases[key]['status'] == 'ready']
        waiting = [strip_wave(releases[key]) for key in sorted(releases)
                   if releases[key]['wave'] == index and releases[key]['status'] != 'ready']
        results.append(dict(index=index, **result, prepared=prepared, waiting=waiting))
    grant_list = [dict(volume=volume, zone=zone, ready_at=ready)
                  for (volume, zone), ready in sorted(grants.items(), key=lambda item: (item[1], item[0]))]
    pods = [releases[key] for key in sorted(releases, key=lambda key: (releases[key]['wave'], key))]
    return dict(ruleset=RULESET, status='blocked' if blocked else 'completed', window=window,
                order=order, existing=occupied, grants=grant_list, pods=pods, waves=results,
                drained=sorted(state.drained), end_minute=state.minute, pending=pending(state),
                availability=check(snapshot.data['budgets'], snapshot.by('workloads'), state, ()))
