from .fields import integer, obj
from .identity import read_scope


def read(raw):
    data = obj(raw, '工作负载')
    return read_scope(data) | {
        'desired': integer(data.get('desired'), '期望副本', 0, 100_000),
        'warmup': integer(data.get('warmup'), '替身回暖分钟', 0, 10_080),
    }


def warmup(workloads, pod):
    return workloads[f'{pod["namespace"]}/{pod["owner"]}']['warmup']
