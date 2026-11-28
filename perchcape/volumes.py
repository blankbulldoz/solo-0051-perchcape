from .errors import InputError
from .fields import identity, obj, texts
from .identity import read_scope

ACCESS_MODES = ('shared', 'exclusive')


def read(raw):
    data = obj(raw, '卷')
    zones = texts(data.get('zones'), '卷允许区')
    if not zones:
        raise InputError('卷至少需要一个允许区')
    mode = data.get('access', 'shared')
    if mode not in ACCESS_MODES:
        raise InputError('卷 access 必须是 shared 或 exclusive')
    record = read_scope(data) | {'zones': zones}
    if mode != 'shared':
        record['access'] = mode
    driver = data.get('driver')
    if driver is not None:
        record['driver'] = identity(driver, '卷驱动')
    return record


def key_of(volume):
    return f'{volume["namespace"]}/{volume["name"]}'


def is_exclusive(volume):
    return volume.get('access') == 'exclusive'


def driver_of(volume):
    return volume.get('driver')


def incompatible(pod, node, volumes):
    namespace = pod['namespace']
    return [name for name in pod['volumes']
            if node['zone'] not in volumes[f'{namespace}/{name}']['zones']]
