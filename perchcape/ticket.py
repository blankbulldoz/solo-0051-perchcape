"""Read a maintenance ticket into the units the wave solver schedules."""
from .errors import InputError
from .fields import array, integer, obj, text, texts


def read(raw, snapshot):
    data = obj(raw, '停机工单')
    nodes = snapshot.by('nodes')
    known = set(nodes)
    batches = []
    seen = set()
    for value in array(data.get('required'), '必撤批次'):
        batch = obj(value, '必撤批次')
        targets = texts(batch.get('nodes'), '必撤批次节点')
        if not targets:
            raise InputError('必撤批次至少需要一个节点')
        unknown = set(targets) - known
        if unknown:
            raise InputError(f'必撤批次涉及未知节点 {", ".join(sorted(unknown))}')
        overlap = seen.intersection(targets)
        if overlap:
            raise InputError(f'节点重复出现在工单中 {", ".join(sorted(overlap))}')
        seen.update(targets)
        batches.append(dict(nodes=targets))
    if not batches:
        raise InputError('停机工单至少需要一个必撤批次')

    optional = obj(data.get('optional', {}), '可选批次')
    candidates = texts(optional.get('candidates', []), '可选候选')
    count = integer(optional.get('count', 0), '可选目标数量', 0, 64)
    if count > len(candidates):
        raise InputError('可选目标数量不能超过候选节点数')
    overlap = seen.intersection(candidates)
    if overlap:
        raise InputError(f'节点重复出现在工单中 {", ".join(sorted(overlap))}')
    unknown = set(candidates) - known
    if unknown:
        raise InputError(f'可选候选涉及未知节点 {", ".join(sorted(unknown))}')
    seen.update(candidates)

    first = None
    if 'first_wave' in data:
        wave = obj(data['first_wave'], '锁定首波')
        targets = texts(wave.get('nodes'), '锁定首波节点')
        if not targets:
            raise InputError('锁定首波至少需要一个节点')
        unknown = set(targets) - known
        if unknown:
            raise InputError(f'锁定首波涉及未知节点 {", ".join(sorted(unknown))}')
        first = dict(nodes=targets, wait=integer(wave.get('wait', 0), '锁定首波等待分钟', 0, 10_080))

    return dict(label=text(data.get('label', '停机工单'), '工单标记'),
                deadline=integer(data.get('deadline'), '最晚收尾分钟', 0, 10_080),
                first=first, batches=batches,
                optional=dict(candidates=candidates, count=count))


def limits(raw):
    data = obj(raw if raw is not None else {}, '求解上限')
    return dict(ms=integer(data.get('ms', 2_000), '求解时间上限毫秒', 1, 60_000),
                steps=integer(data.get('steps', 500_000), '求解步数上限', 1, 10_000_000))
