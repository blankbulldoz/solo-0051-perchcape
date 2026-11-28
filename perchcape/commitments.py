"""时间窗口内的节点维护承诺。

每个承诺把某台节点在一个半开时间区间 [start, end) 内的资源维度预留给特定
案子（case）。区间相邻的两个窗口不会重叠，同一余量可在各自窗口内重复使用；
区间相交时，多个承诺同时生效，按维度叠加扣减。已撤回或在该时刻已过期的承诺
不参与任何核算，因此不会留下幽灵占用。
"""
from dataclasses import dataclass, replace

from .errors import InputError
from .fields import array, flag, integer, obj, text
from .resources import Resources, total

# 与波次等待相同的分钟上限，避免承诺窗口超出预演时间尺度。
MAX_MINUTE = 10_080


@dataclass(frozen=True)
class Commitment:
    case: str
    node: str
    start: int
    end: int
    reserve: Resources
    withdrawn: bool = False

    def active(self, minute):
        return not self.withdrawn and self.start <= minute < self.end

    def as_dict(self):
        return dict(case=self.case, node=self.node, start=self.start, end=self.end,
                    reserve=dict(cpu=self.reserve.cpu, memory=self.reserve.memory, slots=self.reserve.slots),
                    withdrawn=self.withdrawn)


def read(raw, nodes):
    """读取压力变体中的 commitments 列表，未知节点整份拒收。"""
    entries = array(obj(raw, '压力变体').get('commitments', []), '维护承诺')
    cases = set()
    result = []
    for index, entry in enumerate(entries):
        data = obj(entry, f'维护承诺 {index + 1}')
        case = text(data.get('case'), '承诺案子')
        node = text(data.get('node'), '承诺节点')
        if node not in nodes:
            raise InputError(f'维护承诺引用未知节点 {node}')
        start = integer(data.get('start', 0), '承诺开始分钟', 0, MAX_MINUTE)
        end = integer(data.get('end'), '承诺结束分钟', 0, MAX_MINUTE)
        if end <= start:
            raise InputError(f'案子 {case} 的承诺窗口结束分钟必须晚于开始分钟')
        # 未声明的资源维度按 0 处理，与静态节点预留 reserves 的缺省语义一致。
        reserve = Resources(integer(data.get('cpu', 0), '承诺 cpu'),
                           integer(data.get('memory', 0), '承诺 memory'),
                           integer(data.get('slots', 0), '承诺 slots'))
        withdrawn = flag(data.get('withdrawn', False), '承诺撤回标记')
        commitment = Commitment(case, node, start, end, reserve, withdrawn)
        key = (case, node)
        if key in cases:
            raise InputError(f'案子 {case} 对节点 {node} 存在重复承诺')
        cases.add(key)
        result.append(commitment)
    return result


def from_payload(entries):
    """从已归档的归一化承诺重建台账，不再做节点引用校验。"""
    items = []
    for entry in entries:
        data = obj(entry, '归档维护承诺')
        reserve = data['reserve']
        items.append(Commitment(text(data.get('case'), '承诺案子'), text(data.get('node'), '承诺节点'),
                                integer(data.get('start'), '承诺开始分钟', 0, MAX_MINUTE),
                                integer(data.get('end'), '承诺结束分钟', 0, MAX_MINUTE),
                                Resources(integer(reserve.get('cpu'), '承诺 cpu'),
                                          integer(reserve.get('memory'), '承诺 memory'),
                                          integer(reserve.get('slots'), '承诺 slots')),
                                flag(data.get('withdrawn', False), '承诺撤回标记')))
    return Ledger(items)


def overlap_ranges(commitments):
    """把同一节点上相交的承诺切成互不重叠的生效区间。

    返回按 (start, end, 案子列表) 排序的段；撤回与已过期的承诺由调用方在
    具体时刻过滤，这里只做区间切分，相邻窗口各自成段、不会互相叠加。
    """
    live = [item for item in commitments if not item.withdrawn]
    if not live:
        return []
    points = sorted({item.start for item in live} | {item.end for item in live})
    ranges = []
    for left, right in zip(points, points[1:]):
        cases = sorted(item.case for item in live if item.start <= left < item.end)
        if cases:
            ranges.append(dict(start=left, end=right, cases=cases))
    return ranges


class Ledger:
    """某一快照下全部维护承诺的只读台账。"""

    def __init__(self, commitments=()):
        self.commitments = tuple(commitments)
        self.by_node = {}
        for commitment in self.commitments:
            self.by_node.setdefault(commitment.node, []).append(commitment)

    def active(self, node, minute):
        """节点上在 minute 生效的承诺；撤回或过期者天然缺席。"""
        return [item for item in self.by_node.get(node, ()) if item.active(minute)]

    def reserve(self, node, minute):
        return total(item.reserve for item in self.by_node.get(node, ()) if item.active(minute))

    def overlaps(self, node, minute):
        """该时刻起仍在持续的重叠区间及案子；单承诺窗口不视为重叠。

        区间下界夹到查询分钟，回答“从此刻起还要重叠多久”，过期起点不回流。
        """
        active = self.active(node, minute)
        if len(active) < 2:
            return []
        start = max(minute, max(item.start for item in active))
        end = min(item.end for item in active)
        return [dict(start=start, end=end, cases=sorted(item.case for item in active))]

    def segment_details(self, node):
        """按相邻窗口/重叠段给出承诺轨迹，撤回项单独标注且不占资源。"""
        rows = []
        for segment in overlap_ranges(self.by_node.get(node, ())):
            active_cases = set(segment['cases'])
            reserve = total(item.reserve for item in self.by_node.get(node, ())
                            if item.case in active_cases and item.start <= segment['start'] < item.end)
            rows.append(dict(segment, overlapping=len(active_cases) > 1,
                             reserve=dict(cpu=reserve.cpu, memory=reserve.memory, slots=reserve.slots)))
        withdrawn = [item.as_dict() for item in self.by_node.get(node, ()) if item.withdrawn]
        return rows, withdrawn

    def payload(self):
        return [item.as_dict() for item in sorted(self.commitments, key=lambda item: (item.node, item.start, item.case))]

    def with_extension(self, node, case, end):
        """延长指定承诺的窗口，返回新台账，后续诊断随之改变。"""
        updated = tuple(replace(item, end=end) if (item.node, item.case) == (node, case) else item
                        for item in self.commitments)
        if updated == self.commitments:
            raise InputError(f'找不到案子 {case} 对节点 {node} 的承诺')
        return Ledger(updated)

    def without(self, node, case):
        """撤回指定承诺：新台账不再包含其任何占用。"""
        kept = tuple(item for item in self.commitments if (item.node, item.case) != (node, case))
        if len(kept) == len(self.commitments):
            raise InputError(f'找不到案子 {case} 对节点 {node} 的承诺')
        return Ledger(kept)
