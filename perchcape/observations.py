"""受理带采样时刻与可证明有效期的离线观测片段。

采集作业在不同时间分别拿到节点、Pod、卷、工作负载与维护预算。每个片段只声明
对象在某个采样时刻被观测到，并可携带可证明的有效期：``effective_from`` 表示有
证据支持的生效起点（例如预算文档的生效时间），``observed_until`` 表示最后一次
见到该版本的时刻。缺失边界表示该方向没有证据，不能擅自外推。
"""
from . import budget_policy, nodes, pods, volumes, workloads
from .errors import InputError
from .fields import array, integer, obj, text
from .identity import scoped

KINDS = ('nodes', 'workloads', 'pods', 'volumes', 'budgets')
PARSERS = {'nodes': nodes.read, 'workloads': workloads.read, 'pods': pods.read,
           'volumes': volumes.read, 'budgets': budget_policy.read}
KEYS = {'nodes': lambda item: item['name']}
DEFAULT_KEY = scoped


def minute(value, field):
    return integer(value, field, 0, 1_000_000_000)


def object_key(kind, item):
    return KEYS.get(kind, DEFAULT_KEY)(item)


def read_fragment(raw):
    data = obj(raw, '观测片段')
    kind = text(data.get('kind'), '片段类型')
    if kind not in KINDS:
        raise InputError(f'片段类型必须是 {", ".join(KINDS)}')
    sampled = minute(data.get('sampled_at'), '采样时刻')
    effective = data.get('effective_from')
    until = data.get('observed_until')
    start = minute(effective, '生效起点') if effective is not None else sampled
    if start > sampled:
        raise InputError('生效起点不能晚于采样时刻')
    end = minute(until, '最后观测时刻') if until is not None else None
    if end is not None and end < sampled:
        raise InputError('最后观测时刻不能早于采样时刻')
    item = PARSERS[kind](obj(data.get('object'), '片段对象'))
    source = text(data.get('source', f'{kind}-collection'), '采集来源')
    return dict(kind=kind, key=object_key(kind, item), object=item,
                sampled_at=sampled, effective_from=start, observed_until=end,
                proven_from=sampled if effective is None else start, source=source)


def read_bundle(raw):
    data = obj(raw, '观测集合')
    fragments = [read_fragment(entry) for entry in array(data.get('fragments'), '观测片段')]
    if not fragments:
        raise InputError('观测集合至少需要一个片段')
    seen = set()
    for fragment in fragments:
        identity = (fragment['kind'], fragment['key'], fragment['sampled_at'], fragment['source'])
        if identity in seen:
            raise InputError('存在重复的观测片段（类型、对象、采样时刻与来源均相同）')
        seen.add(identity)
    return dict(label=text(data.get('label', '未命名观测集合'), '观测集合标记'),
                fragments=fragments)
