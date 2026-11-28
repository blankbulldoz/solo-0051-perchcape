"""Post-maintenance observation intake and relative-time parsing."""
from datetime import datetime, timezone

from .errors import InputError
from .fields import array, integer, obj, text

MAX_MINUTE = 10_080


def parse_time(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError) as exc:
        raise InputError('时间必须是 ISO 8601 时间戳') from exc
    if parsed.tzinfo is None:
        raise InputError('时间戳必须携带时区')
    return parsed.astimezone(timezone.utc)


def minute_of(stamp, anchor):
    seconds = (stamp - anchor).total_seconds()
    if seconds < 0:
        raise InputError('采样时间不能早于时间锚点')
    if seconds > MAX_MINUTE * 60:
        raise InputError('采样时间超出允许范围')
    if seconds != int(seconds):
        raise InputError('采样时间与锚点必须相差整分钟')
    return int(seconds // 60)


def read(raw, inherited_anchor=None):
    data = obj(raw, '实际采样')
    anchor = None
    if data.get('anchor') is not None:
        anchor = text(data.get('anchor'), '时间锚点')
        parse_time(anchor)
    elif inherited_anchor is not None:
        anchor = inherited_anchor
    entries = []
    for value in array(data.get('observations'), '采样列表'):
        item = obj(value, '采样')
        snapshot = text(item.get('snapshot'), '采样快照')
        note = item.get('note', '')
        note = text(note, '采样备注') if note else ''
        if ('minute' in item) == ('timestamp' in item):
            raise InputError('每条采样必须且只能给出 minute 或 timestamp 之一')
        if 'minute' in item:
            minute = integer(item.get('minute'), '采样分钟', 0, MAX_MINUTE)
            timestamp = None
        else:
            timestamp = text(item.get('timestamp'), '采样时间')
            if anchor is None:
                raise InputError('使用 timestamp 采样时必须提供 anchor')
            minute = minute_of(parse_time(timestamp), parse_time(anchor))
        entries.append(dict(snapshot=snapshot, minute=minute, timestamp=timestamp, note=note))
    if not entries:
        raise InputError('至少提交一条实际采样')
    if len({e['minute'] for e in entries}) != len(entries):
        raise InputError('采样分钟不能重复')
    return dict(anchor=anchor, observations=sorted(entries, key=lambda e: (e['minute'], e['snapshot'])))
