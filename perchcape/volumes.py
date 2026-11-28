from .errors import InputError
from .fields import obj, texts
from .identity import read_scope


def read(raw):
    data = obj(raw, '卷')
    zones = texts(data.get('zones'), '卷允许区')
    if not zones:
        raise InputError('卷至少需要一个允许区')
    return read_scope(data) | {'zones': zones}


def incompatible(pod, node, volumes):
    # Schema 2：未取得卷绑定信息时，无法证明任何节点可挂载，按不可达处理。
    if pod.get('volume_binding') == 'unknown':
        return ['<未采卷绑定>']
    namespace = pod['namespace']
    return [name for name in pod['volumes']
            if node['zone'] not in volumes[f'{namespace}/{name}']['zones']]
