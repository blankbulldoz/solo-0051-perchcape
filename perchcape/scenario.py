from . import clock
from .errors import InputError
from .fields import array, integer, obj, texts
from .resources import Resources


def read(raw, snapshot):
    scenario = obj(raw, '维护方案')
    nodes = snapshot.by('nodes')
    schedule = clock.read_schedule(raw, snapshot)
    waves = []
    scheduled = set()
    clock_marks = set()
    cursor = 0
    for value in array(scenario.get('waves'), '波次'):
        wave = obj(value, '波次')
        targets = texts(wave.get('nodes'), '波次目标')
        if not targets:
            raise InputError('波次至少需要一个节点')
        unknown = set(targets) - nodes.keys()
        duplicates = scheduled.intersection(targets)
        if unknown:
            raise InputError(f'涉及未知节点 {", ".join(sorted(unknown))}')
        if duplicates:
            raise InputError(f'节点重复撤离 {", ".join(sorted(duplicates))}')
        scheduled.update(targets)
        delay = integer(wave.get('wait', 0), '波次前等待分钟', 0, 10_080)
        item = dict(nodes=targets, wait=delay, start_at=None)
        if wave.get('start_at') is not None:
            # 绝对时钟与相对等待互斥：保留旧的 wait 输入，新增明确约定的开工时刻。
            if wave.get('wait') is not None:
                raise InputError('同一波次只能选择波次前等待 wait 或开工时钟 start_at 之一')
            item['start_at'] = clock.parse_clock(wave['start_at'], '波次开工时钟')
            item['wait'] = None
            if item['start_at'] in clock_marks:
                raise InputError('两个波次的开工时钟不能落在同一分钟')
            clock_marks.add(item['start_at'])
        start = resolve_start(cursor, item)
        cursor = start
        waves.append(item)
    if not waves or len(waves) > 64:
        raise InputError('请输入 1–64 个维护波次')
    return dict(origin=schedule['origin'], windows=schedule['windows'], waves=waves)


def resolve_start(cursor, wave):
    """把单波输入解析为时轴分钟：wait 是相对偏移，start_at 取不早于当前时轴光标的时钟。"""
    if wave['start_at'] is None:
        return cursor + wave['wait']
    target = wave['start_at']
    mark = cursor % clock.DAY_MINUTES
    if target > mark:
        return cursor - mark + target
    return cursor - mark + target + clock.DAY_MINUTES


def pressure(raw, snapshot):
    stress = obj(raw, '压力变体')
    offline = texts(stress.get('offline', []), '不可用节点')
    reserves = obj(stress.get('reserves', {}), '节点预留')
    nodes = snapshot.by('nodes')
    unknown = (set(offline) | reserves.keys()) - nodes.keys()
    if unknown:
        raise InputError(f'压力变体引用未知节点 {", ".join(sorted(unknown))}')
    overlap = set(offline) & reserves.keys()
    if overlap:
        raise InputError(f'不可用节点不能同时预留余量 {", ".join(sorted(overlap))}')
    result = {}
    for name, value in sorted(reserves.items()):
        amounts = obj(value, f'{name} 预留')
        result[name] = {k: integer(amounts.get(k, 0), f'{name}.{k}')
                        for k in ('cpu', 'memory', 'slots')}
    return dict(offline=offline, reserves=result)


def reservations(stress):
    return {name: Resources(**value) for name, value in stress['reserves'].items()}
