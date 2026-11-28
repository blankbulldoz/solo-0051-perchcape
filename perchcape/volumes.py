from .errors import InputError
from .fields import obj, texts
from .identity import read_scope


def read(raw):
    data = obj(raw, '卷')
    zones = texts(data.get('zones'), '卷允许区')
    if not zones:
        raise InputError('卷至少需要一个允许区')
    return read_scope(data) | {'zones': zones}


def incompatible(pod, node, volumes, grants=None, minute=0):
    namespace = pod['namespace']
    zone = node['zone']
    grants = grants or {}
    return [name for name in pod['volumes']
            if zone not in volumes[f'{namespace}/{name}']['zones']
            and grants.get((f'{namespace}/{name}', zone), minute + 1) > minute]
