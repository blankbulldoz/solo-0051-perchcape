"""值班观察：对既有方案中替身就绪状态的事实声明。

观察按 (分钟, 类型) 排序后逐条生效，每条只应用一次：
- late / unready / relapsed 表示替身在该分钟未就绪，ready_at 置为未知，
  副本仍留在状态中占用资源，只是不计入预算分子；
- ready 表示值班人确证恢复，ready_at 置为观察分钟。

针对上一代（或不存在）世代的报告记为 stale，不改变状态；
内容完全相同的重复报告记为 duplicate，只生效一次。
"""
from dataclasses import replace

from .errors import InputError
from .fields import array, integer, obj, text


KINDS = ('late', 'unready', 'relapsed', 'ready')
# 同一分钟内的矛盾报告按保守顺序生效：先确证就绪，再标记未就绪。
ORDER = {'ready': 0, 'late': 1, 'unready': 1, 'relapsed': 1}


def read(raw, pods):
    data = obj(raw, '观察')
    pod = text(data.get('pod'), '观察 Pod')
    if pod not in pods:
        raise InputError(f'观察引用了未知 Pod {pod}')
    kind = text(data.get('kind'), '观察类型')
    if kind not in KINDS:
        raise InputError(f'观察类型必须是 {"、".join(KINDS)}')
    return dict(pod=pod,
                generation=integer(data.get('generation'), '观察世代', 0, 10_000),
                minute=integer(data.get('minute'), '观察分钟', 0, 10_080),
                kind=kind)


def read_all(raw, pods):
    items = [read(entry, pods) for entry in array(raw, '观察列表')]
    if not items or len(items) > 256:
        raise InputError('请提交 1–256 条观察')
    return items


class ObservationLog:
    """一个接续段内生效的观察集合，应用结果可回看。"""

    def __init__(self, observations):
        self.report = []
        self.pending = []
        seen = set()
        for entry in sorted(observations,
                            key=lambda e: (e['minute'], ORDER[e['kind']], e['pod'], e['generation'])):
            key = (entry['pod'], entry['generation'], entry['minute'], entry['kind'])
            if key in seen:
                self.report.append(entry | dict(disposition='duplicate'))
                continue
            seen.add(key)
            self.pending.append(entry)

    def apply(self, state, minute):
        """应用该分钟及之前尚未生效的观察，返回本波窗口内生效的条目。"""
        due = [entry for entry in self.pending if entry['minute'] <= minute]
        self.pending = [entry for entry in self.pending if entry['minute'] > minute]
        applied = []
        for entry in due:
            replica = state.replicas[entry['pod']]
            if replica.generation != entry['generation']:
                self.report.append(entry | dict(disposition='stale', actual=replica.generation))
                continue
            ready_at = entry['minute'] if entry['kind'] == 'ready' else None
            state.replicas[entry['pod']] = replace(replica, ready_at=ready_at)
            self.report.append(entry | dict(disposition='applied'))
            applied.append(entry)
        return applied
