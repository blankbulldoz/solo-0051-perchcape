from .errors import InputError
from .fields import array, integer, obj, text, texts
from .resources import Resources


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


def authorizations(raw, snapshot):
    """Read storage grants used to test a storage suggestion."""
    data = obj(raw, '存储授权')
    unknown = set(data) - {'grants'}
    if unknown:
        raise InputError(f'存储授权含未知字段 {", ".join(sorted(unknown))}')
    volumes = snapshot.by('volumes')
    known_zones = {node['zone'] for node in snapshot.data['nodes']}
    grants = []
    for value in array(data.get('grants', []), '存储授权列表'):
        grant = obj(value, '存储授权')
        extra = set(grant) - {'volume', 'zone'}
        if extra:
            raise InputError(f'存储授权含未知字段 {", ".join(sorted(extra))}')
        volume = text(grant.get('volume'), '授权卷')
        zone = text(grant.get('zone'), '授权卷区')
        namespace, _, name = volume.partition('/')
        if not namespace or not name or '/' in name or f'{namespace}/{name}' not in volumes:
            raise InputError(f'存储授权引用未知卷 {volume}')
        if zone not in known_zones:
            raise InputError(f'存储授权引用未知卷区 {zone}')
        grants.append(dict(volume=volume, zone=zone))
    if len({(grant['volume'], grant['zone']) for grant in grants}) != len(grants):
        raise InputError('存储授权不能重复')
    return sorted(grants, key=lambda grant: (grant['volume'], grant['zone']))
