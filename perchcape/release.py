from .errors import InputError
from .fields import array, integer, obj, text, texts
from .identity import scoped


def read(raw, snapshot):
    """Read the agreed release moment and ordered batches.

    Each batch lists the pods it rolls and the absolute minute at which its
    release stand-ins become ready, on the same clock as the maintenance
    waves. Batches roll at the agreed moment; their stand-ins enter the ready
    count only once ``ready`` is reached, so a release can hold capacity while
    still failing a readiness floor.
    """
    data = obj(raw, '发布方案')
    at = integer(data.get('at'), '发布日期', 0, 1_000_000)
    known = snapshot.by('pods')
    batches = []
    claimed = {}
    for value in array(data.get('batches'), '发布批次'):
        batch = obj(value, '发布批次')
        name = text(batch.get('name'), '发布批次名称')
        if any(existing['name'] == name for existing in batches):
            raise InputError(f'发布批次重复 {name}')
        ready = integer(batch.get('ready'), f'{name} 就绪分钟', 0, 1_000_000)
        if ready < at:
            raise InputError(f'发布批次 {name} 的就绪分钟不能早于发布日期 {at}')
        pods = texts(batch.get('pods'), f'{name} 发布 Pod')
        if not pods:
            raise InputError(f'发布批次 {name} 至少需要一个 Pod')
        for key in pods:
            replica = known.get(key)
            if replica is None:
                raise InputError(f'发布批次 {name} 引用未知 Pod {key}')
            if replica['mode'] != 'managed':
                raise InputError(f'发布批次 {name} 只能滚动托管 Pod，{key} 是 {replica["mode"]}')
            if key in claimed:
                raise InputError(f'发布批次 {name} 与 {claimed[key]} 重复声明 Pod {key}')
            claimed[key] = name
        batches.append(dict(name=name, ready=ready, pods=pods))
    if not batches:
        raise InputError('发布方案至少需要一个批次')
    return dict(at=at, batches=batches)


def conflicts(snapshot, plan, waves):
    """Pods that sit on a maintenance target and also roll in a release batch."""
    origin = {scoped(pod): pod['node'] for pod in snapshot.data['pods']}
    targets = {node for wave in waves for node in wave['nodes']}
    rows = [dict(pod=pod, batch=batch['name'], ready=batch['ready'], node=origin[pod],
                 resolution='release_first')
            for batch in plan['batches'] for pod in batch['pods'] if origin[pod] in targets]
    return sorted(rows, key=lambda row: (row['pod'], row['batch']))
