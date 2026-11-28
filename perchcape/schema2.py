"""Schema 2 节点、Pod 读取器。

与 Schema 1 的差异：
- capacity/request 的 CPU 与内存改为带单位资源量（见 quantities），槽位仍是计数；
- Pod 新增 volume_binding，显式区分「未引用卷」「未取得卷绑定信息」「绑定已采」。
"""
from .errors import InputError
from .fields import flag, identity, integer, mapping, obj, text, texts
from .identity import read_scope
from .quantities import parse, read as read_quantity, to_base
from .resources import Resources

BINDING_STATES = ('absent', 'unknown', 'bound')


def _quantity(raw, field, kind):
    """受理资源量并在读取时即校验基准单位换算，拒绝非整数倍/越界值。"""
    quantity = read_quantity(raw, field, kind)
    to_base(quantity, field, kind)
    return quantity


def read_node(raw):
    data = obj(raw, '节点')
    capacity = obj(data.get('capacity'), '节点 capacity')
    return {
        'name': identity(data.get('name'), '节点名'),
        'uid': text(data.get('uid'), '节点 UID'),
        'zone': text(data.get('zone'), '节点区'),
        'capacity': {
            'cpu': _quantity(capacity.get('cpu'), 'CPU', 'cpu'),
            'memory': _quantity(capacity.get('memory'), '内存', 'memory'),
            'slots': integer(capacity.get('slots'), '槽位'),
        },
        'labels': mapping(data.get('labels', {}), '节点标签'),
        'taints': texts(data.get('taints', []), '节点污点'),
        'schedulable': flag(data.get('schedulable', True), '节点可调度'),
    }


def node_capacity(node):
    capacity = node['capacity']
    return Resources(cpu=parse(capacity['cpu'], 'CPU', 'cpu'),
                     memory=parse(capacity['memory'], '内存', 'memory'),
                     slots=capacity['slots'])


def read_pod(raw):
    data = obj(raw, 'Pod')
    request = obj(data.get('request'), 'Pod request')
    owner = data.get('owner')
    mode = data.get('mode', 'managed')
    if mode not in ('managed', 'daemon', 'pinned'):
        raise InputError('Pod mode 必须是 managed、daemon 或 pinned')
    if mode == 'managed' and owner is None:
        raise InputError('托管 Pod 必须声明 owner')
    binding = text(data.get('volume_binding'), '卷绑定状态')
    if binding not in BINDING_STATES:
        raise InputError('卷绑定状态必须是 absent、unknown 或 bound')
    record = read_scope(data) | {
        'uid': text(data.get('uid'), 'Pod UID'),
        'node': identity(data.get('node'), 'Pod 所在节点'),
        'owner': identity(owner, 'Pod 工作负载') if owner is not None else None,
        'mode': mode,
        'ready': flag(data.get('ready'), 'Pod 就绪'),
        'request': {
            'cpu': _quantity(request.get('cpu'), 'CPU 请求', 'cpu'),
            'memory': _quantity(request.get('memory'), '内存请求', 'memory'),
        },
        'labels': mapping(data.get('labels', {}), 'Pod 标签'),
        'node_selector': mapping(data.get('node_selector', {}), 'Pod 节点选择器'),
        'tolerations': texts(data.get('tolerations', []), 'Pod 容忍项'),
        'volumes': texts(data.get('volumes', []), 'Pod 引用卷'),
        'volume_binding': binding,
    }
    if binding == 'absent' and record['volumes']:
        raise InputError(f'{record["namespace"]}/{record["name"]} 声明了卷就不能标记为未引用卷')
    if binding == 'bound' and not record['volumes']:
        raise InputError(f'{record["namespace"]}/{record["name"]} 未引用卷却标记为绑定已采')
    return record


def pod_request(pod):
    return Resources(cpu=parse(pod['request']['cpu'], 'CPU 请求', 'cpu'),
                     memory=parse(pod['request']['memory'], '内存请求', 'memory'),
                     slots=1)
