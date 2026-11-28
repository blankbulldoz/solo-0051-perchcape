from .errors import InputError
from .fields import obj, text, texts
from .identity import read_scope


def read(raw):
    data = obj(raw, '卷')
    zones = texts(data.get('zones'), '卷允许区')
    if not zones:
        raise InputError('卷至少需要一个允许区')
    record = read_scope(data) | {'zones': zones}
    storage = data.get('storage')
    if storage is not None:
        record['storage'] = text(storage, '卷存储标识')
    return record


def incompatible(pod, node, volumes):
    namespace = pod['namespace']
    return [name for name in pod['volumes']
            if node['zone'] not in volumes[f'{namespace}/{name}']['zones']]
