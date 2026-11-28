from .fields import flag, identity, integer, mapping, obj, text, texts
from .resources import Resources
from . import schema2


def read(raw):
    data = obj(raw, '节点')
    capacity = obj(data.get('capacity'), '节点 capacity')
    return {
        'name': identity(data.get('name'), '节点名'),
        'uid': text(data.get('uid'), '节点 UID'),
        'zone': text(data.get('zone'), '节点区'),
        'capacity': dict(cpu=integer(capacity.get('cpu'), 'CPU'),
                         memory=integer(capacity.get('memory'), '内存'),
                         slots=integer(capacity.get('slots'), '槽位')),
        'labels': mapping(data.get('labels', {}), '节点标签'),
        'taints': texts(data.get('taints', []), '节点污点'),
        'schedulable': flag(data.get('schedulable', True), '节点可调度'),
    }


def capacity(node):
    if isinstance(node['capacity']['cpu'], dict):
        return schema2.node_capacity(node)
    return Resources(**node['capacity'])


def selector_matches(labels, selector):
    return all(labels.get(key) == value for key, value in selector.items())
