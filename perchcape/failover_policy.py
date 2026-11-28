from .errors import InputError
from .fields import array, flag, integer, obj, text, texts


def read(raw, snapshot):
    """解析临时切区应急策略；只读快照，不改动任何采集对象。"""
    policy = obj(raw, '应急策略')
    nodes = snapshot.by('nodes')
    workloads = snapshot.by('workloads')
    volumes = snapshot.by('volumes')
    known_zones = {node['zone'] for node in nodes.values()}

    source_zone = text(policy.get('source_zone'), '故障区')
    if source_zone not in known_zones:
        raise InputError(f'故障区 {source_zone} 未出现在快照节点中')

    matrix = {}
    for row in array(policy.get('zone_latency', []), '跨区延迟'):
        entry = obj(row, '跨区延迟')
        target = text(entry.get('zone'), '延迟目标区')
        if target == source_zone:
            raise InputError('跨区延迟不需要声明故障区自身')
        if target not in known_zones:
            raise InputError(f'延迟目标区 {target} 未出现在快照节点中')
        if target in matrix:
            raise InputError(f'跨区延迟重复声明 {target}')
        matrix[target] = integer(entry.get('latency'), f'{target} 跨区延迟毫秒', 0, 100_000)
    if not matrix:
        raise InputError('应急策略至少需要一条跨区延迟')

    profiles = {}
    for row in array(policy.get('workloads', []), '工作负载应急画像'):
        entry = obj(row, '工作负载应急画像')
        key = f'{text(entry.get("namespace"), "命名空间")}/{text(entry.get("name"), "工作负载名称")}'
        if key not in workloads:
            raise InputError(f'应急画像引用未知工作负载 {key}')
        if key in profiles:
            raise InputError(f'工作负载应急画像重复声明 {key}')
        priority = integer(entry.get('priority', 100), f'{key} 优先级', 1, 100)
        budget = integer(entry.get('latency_budget'), f'{key} 跨区延迟预算毫秒', 0, 100_000)
        profiles[key] = dict(priority=priority, latency_budget=budget)
    if not profiles:
        raise InputError('应急策略至少需要一个工作负载画像')

    movable = {}
    for row in array(policy.get('movable_volumes', []), '可迁卷'):
        entry = obj(row, '可迁卷')
        key = f'{text(entry.get("namespace"), "命名空间")}/{text(entry.get("name"), "卷名称")}'
        if key not in volumes:
            raise InputError(f'可迁卷引用未知卷 {key}')
        if key in movable:
            raise InputError(f'可迁卷重复声明 {key}')
        target_zones = texts(entry.get('zones'), f'{key} 可迁目标区')
        unknown = (set(target_zones) - set(matrix)) | ({source_zone} & set(target_zones))
        if unknown:
            raise InputError(f'{key} 的可迁目标区 {", ".join(sorted(unknown))} 缺少延迟依据')
        movable[key] = dict(zones=target_zones,
                            detach=integer(entry.get('detach_minutes', 0), f'{key} 卸卷分钟', 0, 10_080),
                            attach=integer(entry.get('attach_minutes', 0), f'{key} 挂卷分钟', 0, 10_080))

    reflow_batch = integer(policy.get('reflow_batch', 1), '每批回迁副本数', 1, 100)
    return dict(source_zone=source_zone, zone_latency=matrix, workloads=profiles,
                movable_volumes=movable, reflow_batch=reflow_batch,
                assume_recovered=flag(policy.get('assume_recovered', False), '假定故障区恢复'))


def priority_of(profiles, pod):
    return profiles.get(f'{pod["namespace"]}/{pod["owner"]}', {}).get('priority', 100)


def budget_of(profiles, pod):
    return profiles[f'{pod["namespace"]}/{pod["owner"]}']['latency_budget']


def has_profile(profiles, pod):
    return f'{pod["namespace"]}/{pod["owner"]}' in profiles
