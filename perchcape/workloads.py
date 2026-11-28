from .fields import integer, obj, text
from .identity import read_scope


def read(raw):
    data = obj(raw, '工作负载')
    result = read_scope(data) | {
        'desired': integer(data.get('desired'), '期望副本', 0, 100_000),
        'warmup': integer(data.get('warmup'), '替身回暖分钟', 0, 10_080),
    }
    zone = data.get('zone')
    if zone is not None:
        result['zone'] = text(zone, '工作负载偏好区')
    return result
