from .errors import InputError
from .fields import array, identity, integer, obj, text, texts
from .identity import read_scope

MAX_MINUTE = 10_080


def _holder(raw):
    data = obj(raw, '卷附件持有项')
    pod = text(data.get('pod'), '附件持有 Pod')
    namespace, separator, name = pod.partition('/')
    if not separator or not namespace or not name:
        raise InputError('附件持有 Pod 必须使用 命名空间/名称 标识')
    return {'pod': pod,
            'release_at': integer(data.get('release_at'), '附件持有 Pod 预计释放分钟', 0, MAX_MINUTE)}


def _attachment(raw):
    data = obj(raw, '卷附件')
    holders = [_holder(item) for item in array(data.get('holders', []), '卷附件持有项')]
    if len({item['pod'] for item in holders}) != len(holders):
        raise InputError('同一卷附件不能重复登记持有 Pod')
    return {'node': identity(data.get('node'), '卷附件所在节点'),
            'detach_at': integer(data.get('detach_at'), '卷附件预计解绑分钟', 0, MAX_MINUTE),
            'holders': sorted(holders, key=lambda item: item['pod'])}


def read(raw):
    data = obj(raw, '卷')
    zones = texts(data.get('zones'), '卷允许区')
    if not zones:
        raise InputError('卷至少需要一个允许区')
    record = read_scope(data) | {'zones': zones}
    if data.get('attachments') is not None:
        attachments = [_attachment(item) for item in array(data.get('attachments'), '卷附件')]
        attachments.sort(key=lambda item: item['node'])
        # 空附件列表与旧采样等价，归一化后不保留该字段。
        if attachments:
            record['attachments'] = attachments
    return record


def sampled(volume):
    return bool(volume.get('attachments'))


def release_minute(attachment):
    """附件可在别处重挂的最早分钟：解绑完成且所有持有者都已释放。"""
    return max([attachment['detach_at'], *(item['release_at'] for item in attachment['holders'])])


def evaluate_volume(name, volume, node, minute):
    """在指定时点判断卷对目标节点的可挂性，检查与试算共用同一结论。"""
    if node['zone'] not in volume['zones']:
        return {'volume': name, 'status': 'blocked', 'mode': 'zone',
                'zone': node['zone'], 'zones': volume['zones']}
    if not sampled(volume):
        return {'volume': name, 'status': 'ready', 'mode': 'licensed'}
    target = node['name']
    for attachment in volume['attachments']:
        if attachment['node'] == target:
            # 附件已在同节点：替身可立即重新挂载，无需等待跨节点解绑。
            return {'volume': name, 'status': 'ready', 'mode': 'same_node', 'node': target,
                    'released_at': release_minute(attachment)}
    active = [(release_minute(attachment), attachment['node'])
              for attachment in volume['attachments'] if release_minute(attachment) > minute]
    if active:
        available_at, attached_node = max(active)
        return {'volume': name, 'status': 'waiting', 'mode': 'reattach',
                'node': attached_node, 'available_at': available_at}
    released_at, attached_node = max((release_minute(attachment), attachment['node'])
                                     for attachment in volume['attachments'])
    return {'volume': name, 'status': 'ready', 'mode': 'released',
            'node': attached_node, 'released_at': released_at}


def incompatible(pod, node, volumes):
    namespace = pod['namespace']
    return [name for name in pod['volumes']
            if node['zone'] not in volumes[f'{namespace}/{name}']['zones']]
