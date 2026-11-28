from .errors import InputError
from .fields import integer, mapping, obj
from .identity import read_scope
from .nodes import selector_matches


def read(raw):
    data = obj(raw, '预算')
    present = [key for key in ('min_available', 'max_unavailable') if key in data]
    if len(present) != 1:
        raise InputError('预算必须声明一个 min_available 或 max_unavailable')
    key = present[0]
    bound = data[key]
    if isinstance(bound, str) and bound.endswith('%') and bound[:-1].isascii() and bound[:-1].isdigit() and len(bound) <= 4:
        bound = f'{integer(int(bound[:-1]), key, 0, 100)}%'
    else:
        bound = integer(bound, key, 0, 100_000)
    budget = read_scope(data) | {'selector': mapping(data.get('selector'), '预算选择器'), key: bound}
    if 'zone_min_available' in data:
        budget['zone_min_available'] = integer(data['zone_min_available'], 'zone_min_available', 0, 100_000)
    return budget


def matches(budget, pod):
    return (pod['namespace'] == budget['namespace'] and pod['mode'] == 'managed'
            and selector_matches(pod['labels'], budget['selector']))


def threshold(budget, desired):
    minimum = 'min_available' in budget
    bound = next(budget[key] for key in ('min_available', 'max_unavailable') if key in budget)
    value = (desired * int(bound[:-1]) + 99) // 100 if isinstance(bound, str) else bound
    return value if minimum else max(0, desired - value)
