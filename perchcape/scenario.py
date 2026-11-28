from .errors import InputError
from .fields import array, integer, number, obj, texts
from .resources import Resources

DEFAULT_SEARCH_SECONDS = 2.0


def read(raw, snapshot):
    scenario = obj(raw, '维护方案')
    nodes = snapshot.by('nodes')
    waves = []
    scheduled = set()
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
        waves.append(dict(nodes=targets, wait=integer(wave.get('wait', 0), '波次前等待分钟', 0, 10_080)))
    if not waves or len(waves) > 64:
        raise InputError('请输入 1–64 个维护波次')
    return waves


def search_options(raw):
    """Parse the optional whole-wave search budget.

    deadline_seconds=0 means greedy-only; positive values cap the rescue search.
    """
    payload = raw.get('search', {})
    if payload is None:
        payload = {}
    payload = obj(payload, '整波搜索')
    deadline = number(payload.get('deadline_seconds', DEFAULT_SEARCH_SECONDS),
                      '整波搜索时限秒数', 0.0, 60.0)
    return dict(deadline_seconds=deadline)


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


def historical_placements(archive, snapshot_id, pod_keys):
    """Collect the last successful destination per pod from prior completed waves.

    Archive ids are content fingerprints and stored sorted; later archives override
    earlier ones, so repeated rehearsals deterministically keep their proven
    placement. Only complete waves contribute, and only pods still present in the
    current snapshot are returned.
    """
    wanted = set(pod_keys)
    hints = {}
    sources = {}
    for identity in archive.store.keys('rehearsals'):
        record = archive.get(identity)
        if record['inputs'].get('snapshot') != snapshot_id:
            continue
        if record['result']['status'] != 'completed':
            continue
        for wave in record['result']['waves']:
            if wave.get('status') != 'completed':
                continue
            for move in wave.get('moves', []):
                key = move['pod']
                if key in wanted:
                    hints[key] = move['to_node']
                    sources[key] = identity
    return hints, sources

