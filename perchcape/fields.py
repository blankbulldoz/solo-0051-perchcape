from .errors import InputError


def obj(value, field):
    if not isinstance(value, dict):
        raise InputError(f'{field} 必须是对象')
    return value


def array(value, field):
    if not isinstance(value, list):
        raise InputError(f'{field} 必须是数组')
    return value


def text(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise InputError(f'{field} 必须是 1–200 字符的非空字符串')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise InputError(f'{field} 必须是有效的 Unicode 字符串') from exc
    return value


def integer(value, field, minimum=0, maximum=1_000_000_000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise InputError(f'{field} 必须是 {minimum}–{maximum} 的整数')
    return value


def number(value, field, minimum=0.0, maximum=60.0):
    if type(value) not in (int, float) or isinstance(value, bool) or not minimum <= float(value) <= maximum:
        raise InputError(f'{field} 必须是 {minimum:g}–{maximum:g} 之间的数值')
    return float(value)


def flag(value, field):
    if type(value) is not bool:
        raise InputError(f'{field} 必须是真或假')
    return value


def texts(value, field):
    items = [text(item, field) for item in array(value, field)]
    if len(items) != len(set(items)):
        raise InputError(f'{field} 不能包含重复值')
    return sorted(items)


def mapping(value, field):
    return {text(k, field): text(v, field) for k, v in obj(value, field).items()}


def identity(value, field):
    result = text(value, field)
    if '/' in result:
        raise InputError(f'{field} 不能含有 /')
    return result
