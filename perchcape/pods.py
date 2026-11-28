from .errors import InputError
from .fields import flag, identity, integer, mapping, obj, text, texts
from .identity import read_scope
from .resources import Resources
from . import schema2


def read(raw):
    data = obj(raw, 'Pod')
    request = obj(data.get('request'), 'Pod request')
    owner = data.get('owner')
    mode = data.get('mode', 'managed')
    if mode not in ('managed', 'daemon', 'pinned'):
        raise InputError('Pod mode 必须是 managed、daemon 或 pinned')
    if mode == 'managed' and owner is None:
        raise InputError('托管 Pod 必须声明 owner')
    return read_scope(data) | {
        'uid': text(data.get('uid'), 'Pod UID'),
        'node': identity(data.get('node'), 'Pod 所在节点'),
        'owner': identity(owner, 'Pod 工作负载') if owner is not None else None,
        'mode': mode,
        'ready': flag(data.get('ready'), 'Pod 就绪'),
        'request': dict(cpu=integer(request.get('cpu'), 'CPU 请求'),
                        memory=integer(request.get('memory'), '内存请求')),
        'labels': mapping(data.get('labels', {}), 'Pod 标签'),
        'node_selector': mapping(data.get('node_selector', {}), 'Pod 节点选择器'),
        'tolerations': texts(data.get('tolerations', []), 'Pod 容忍项'),
        'volumes': texts(data.get('volumes', []), 'Pod 引用卷'),
    }


def request(pod):
    if isinstance(pod['request']['cpu'], dict):
        return schema2.pod_request(pod)
    return Resources(**pod['request'], slots=1)
