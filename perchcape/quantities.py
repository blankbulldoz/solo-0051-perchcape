"""Schema 2 带单位资源量：受理、单位换算与规范化。

Schema 1 的 CPU/内存是无单位整数（CPU=毫核，内存=MiB）。Schema 2 把同一含义
显式表达为 ``{"amount", "unit"}``，允许使用不同单位记录等价数值（例如 2400 毫核
与 2.4 核）。所有内部核算仍使用基准单位整数：CPU 毫核、内存 MiB、槽位为计数。
"""
from decimal import Decimal, InvalidOperation

from .errors import InputError
from .fields import integer, text

# 单位 -> (基准单位, 换算到基准单位的十进制因子)
CPU_UNITS = {'m': 1, 'core': 1000, 'cores': 1000}
MEMORY_UNITS = {'MiB': 1, 'GiB': 1024, 'M': 1, 'G': 1024}
SLOTS_UNITS = {'count': 1}
SCALES = {'cpu': CPU_UNITS, 'memory': MEMORY_UNITS, 'slots': SLOTS_UNITS}
# Schema 1 无单位整数与 Schema 2 基准单位的对应关系
LEGACY_UNIT = {'cpu': 'm', 'memory': 'MiB', 'slots': 'count'}
MAX_BASE = 1_000_000_000


def _canonical_amount(value):
    """把十进制数值规范化为不含科学计数法、无多余尾零的字符串。"""
    text_value = format(value.normalize(), 'f')
    if '.' in text_value:
        text_value = text_value.rstrip('0').rstrip('.')
    return text_value or '0'


def read(raw, field, kind):
    """受理 Schema 2 资源量对象，返回规范化的 ``{amount, unit}``。

    amount 接受字符串或 JSON 整数（不接受浮点，避免二进制浮点歧义）；
    unit 必须是该资源种类允许的单位。
    """
    if not isinstance(raw, dict):
        raise InputError(f'{field} 必须是带 amount 与 unit 的资源量对象')
    unit = text(raw.get('unit'), f'{field}.unit')
    scales = SCALES[kind]
    if unit not in scales:
        options = '、'.join(sorted(scales))
        raise InputError(f'{field}.unit 必须是 {options} 之一')
    amount = raw.get('amount')
    if type(amount) is bool or not isinstance(amount, (str, int)):
        raise InputError(f'{field}.amount 必须是数字字符串或整数')
    if isinstance(amount, str):
        try:
            decimal_value = Decimal(amount.strip())
        except InvalidOperation as exc:
            raise InputError(f'{field}.amount 不是合法数字') from exc
        if not decimal_value.is_finite():
            raise InputError(f'{field}.amount 必须是有限数值')
    else:
        decimal_value = Decimal(amount)
    if decimal_value < 0:
        raise InputError(f'{field}.amount 不能为负')
    return {'amount': _canonical_amount(decimal_value), 'unit': unit}


def to_base(quantity, field, kind):
    """把规范化资源量换算为基准单位整数；非整数倍或越界均拒绝。"""
    factor = SCALES[kind][quantity['unit']]
    try:
        base = (Decimal(quantity['amount']) * factor).to_integral_value()
        if base != Decimal(quantity['amount']) * factor:
            raise InputError(f'{field} 换算到基准单位后必须为整数')
    except InvalidOperation as exc:
        raise InputError(f'{field} 不是合法资源量') from exc
    value = int(base)
    if not 0 <= value <= MAX_BASE:
        raise InputError(f'{field} 必须换算为 0–{MAX_BASE} 的基准单位整数')
    return value


def parse(raw, field, kind):
    """一步完成受理与换算，返回基准单位整数。"""
    return to_base(read(raw, field, kind), field, kind)


def from_base(value, kind, unit=None):
    """把基准单位整数表达为 Schema 2 资源量，默认使用基准单位。"""
    base = integer(value, field=f'{kind} 基准量', minimum=0, maximum=MAX_BASE)
    chosen = unit or LEGACY_UNIT[kind]
    factor = SCALES[kind][chosen]
    amount = Decimal(base) / factor
    return {'amount': _canonical_amount(amount), 'unit': chosen}
