"""统一时轴与维护窗口约定。

所有时间都用“相对零点的整数分钟”表达，避免依赖本地时区或日历库：
跨午夜就是同一条时轴上的第 1440 分钟及之后，重复提交因此与时区无关。

边界约定（与替身回暖的半开区间保持一致）：
- 替身 ``ready_at <= minute`` 即就绪，即在 ready_at 那一分钟的开始已计入预算；
- 维护窗口是半开区间 ``[open, close)``，open 那一分钟可开工，close 那一分钟已关闭；
- 同一分钟先处理窗口开闭，再处理替身就绪，最后做预算核对。因此当一个窗口在
  第 t 分钟关闭、另一个在第 t 分钟打开、两批替身也在第 t 分钟就绪时，开工判断
  完全由该显式顺序决定，而不是依赖集合遍历顺序。
"""

from .errors import InputError
from .fields import array, obj, text

DAY_MINUTES = 1440


def parse_clock(value, field):
    """解析 HH:MM 为 0–1439 的分钟数；只做字符串解析，不接触本地时区。"""
    if type(value) is not str:
        raise InputError(f'{field} 必须是 HH:MM 形式的时钟时间')
    parts = value.split(':')
    if len(parts) != 2 or not all(part.isascii() and part.isdigit() and len(part) == 2 for part in parts):
        raise InputError(f'{field} 必须是 HH:MM 形式的时钟时间')
    hour, minute = int(parts[0]), int(parts[1])
    if hour > 23 or minute > 59:
        raise InputError(f'{field} 的小时需在 00–23、分钟需在 00–59')
    return hour * 60 + minute


def format_clock(minute):
    """把时轴分钟格式化为带日序号的时钟，例如 1500 -> ``01:00(+1)``。"""
    day, mark = divmod(int(minute), DAY_MINUTES)
    clock = f'{mark // 60:02d}:{mark % 60:02d}'
    return f'{clock}(+{day})' if day else clock


def wraps(open_minute, close_minute):
    """窗口是否跨过午夜（含在午夜整点闭合的情形）。"""
    return close_minute <= open_minute


def is_open(window, minute):
    """半开区间判定：open 分钟可开工，close 分钟已关闭；按时轴取模支持跨日。"""
    start, end = window['open'], window['close']
    mark = minute % DAY_MINUTES
    if not wraps(start, end):
        return start <= mark < end
    return mark >= start or mark < end


def duration(window):
    """单个窗口区间在时轴上的持续分钟数，恒为正。"""
    return (window['close'] - window['open']) % DAY_MINUTES


def interval_start(window, minute):
    """``minute`` 所在（或最近一个已开始的）窗口区间的时轴起点。"""
    start, end = window['open'], window['close']
    mark = minute % DAY_MINUTES
    base = minute - mark
    if wraps(start, end) and mark < end:
        base -= DAY_MINUTES
    return base + start


def next_open(window, minute):
    """下一次打开的时轴分钟；正处于打开区间时返回当前分钟。"""
    if is_open(window, minute):
        return minute
    mark = minute % DAY_MINUTES
    start = window['open']
    if mark == start:
        return minute + DAY_MINUTES
    return minute + (start - mark) % DAY_MINUTES


def next_close(window, minute):
    """当前打开区间的闭合分钟；未打开时返回下一个区间的闭合分钟。"""
    opening = interval_start(window, minute) if is_open(window, minute) else next_open(window, minute)
    return opening + duration(window)


def read_window(raw, index, known_nodes):
    data = obj(raw, f'维护窗口 {index}')
    name = text(data.get('name'), '维护窗口名称')
    nodes = array(data.get('nodes'), f'{name} 窗口节点')
    if not nodes:
        raise InputError(f'维护窗口 {name} 至少约束一个节点')
    targets = sorted(text(node, f'{name} 窗口节点') for node in nodes)
    unknown = set(targets) - known_nodes
    if unknown:
        raise InputError(f'维护窗口 {name} 引用未知节点 {", ".join(sorted(unknown))}')
    start = parse_clock(data.get('open'), f'{name} 打开时刻')
    end = parse_clock(data.get('close'), f'{name} 闭合时刻')
    if start == end:
        raise InputError(f'维护窗口 {name} 的打开与闭合不能是同一分钟')
    return dict(name=name, nodes=targets, open=start, close=end, wrap=wraps(start, end))


def read_schedule(raw, snapshot):
    """读取方案中的可选调度约定；没有 schedule 时窗口约束为空、零点为 00:00。"""
    raw_schedule = raw.get('schedule')
    if raw_schedule is None:
        return dict(origin=0, windows=[])
    schedule = obj(raw_schedule, '调度约定')
    origin = parse_clock(schedule.get('origin', '00:00'), '时轴零点')
    known = set(snapshot.by('nodes'))
    records = [read_window(entry, index + 1, known)
               for index, entry in enumerate(array(schedule.get('windows', []), '维护窗口'))]
    names = [item['name'] for item in records]
    if len(names) != len(set(names)):
        raise InputError('维护窗口名称不能重复')
    return dict(origin=origin, windows=records)
