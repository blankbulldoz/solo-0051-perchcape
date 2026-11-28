"""Rehearsal rule versions.

Every archived rehearsal names the ruleset that produced it.  The registry keeps
the executable versions next to the rule changes introduced by each version, so
a contrast can name the rule change that first moved a conclusion instead of
only reporting that two results differ.
"""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Change:
    id: str
    label: str
    kind: str  # warmup | volume
    value: int | bool | None = None


@dataclass(frozen=True)
class Ruleset:
    id: str
    label: str
    previous: str | None
    changes: tuple[Change, ...] = ()
    minimum_warmup: int = 0
    volume_priority: bool = False
    executable: bool = True
    note: str | None = None

    def warmup(self, workload):
        """Minutes a replacement needs before it becomes ready."""
        return max(workload['warmup'], self.minimum_warmup)

    def prefers_volume(self, pod):
        """Whether volume-bearing replicas are placed before plain replicas."""
        return self.volume_priority and bool(pod['volumes'])


WARMUP_FLOOR = Change('warmup.floor', '替身最短回暖一分钟', 'warmup', 1)
VOLUME_PRIORITY = Change('volume.priority', '含卷替身优先落位', 'volume', True)

RULESETS = {
    'perchcape-0': Ruleset(
        'perchcape-0', '退役预演规则', None, executable=False,
        note='该规则版本的模拟器未随当前服务发布。档案可以读取和导出，但不能在原规则下在线复算。'),
    'perchcape-1': Ruleset('perchcape-1', '旧预演规则', 'perchcape-0'),
    'perchcape-2': Ruleset('perchcape-2', '当前预演规则', 'perchcape-1',
                           (WARMUP_FLOOR, VOLUME_PRIORITY),
                           minimum_warmup=WARMUP_FLOOR.value,
                           volume_priority=VOLUME_PRIORITY.value),
}
CURRENT_ID = 'perchcape-2'


def current():
    return RULESETS[CURRENT_ID]


def get(version):
    return RULESETS.get(version) if isinstance(version, str) else None


def executable(version):
    ruleset = get(version)
    return bool(ruleset and ruleset.executable)


def path(old, new):
    """Rulesets from ``old`` to ``new`` in lineage order, inclusive.

    ``None`` when the lineage does not connect the two versions.
    """
    before, after = get(old), get(new)
    if before is None or after is None:
        return None
    chain = [after]
    while chain[-1].id != old:
        previous = chain[-1].previous
        if previous is None:
            return None
        parent = get(previous)
        if parent is None:
            return None
        chain.append(parent)
    return list(reversed(chain))


def lineage(old, new):
    """Describe how ``old`` relates to ``new``.

    ``changes`` is the list of registered rule changes after ``old`` up to
    ``new``.  ``exhaustive`` is false when a ruleset on the path is retired, so
    the registered changes do not necessarily cover that version's behaviour.
    """
    chain = path(old, new)
    if chain is None:
        return None
    return dict(path=[version.id for version in chain],
                changes=[change for version in chain[1:] for change in version.changes],
                exhaustive=all(version.executable for version in chain))


def derive(base, changes, label=None):
    """Build a probe ruleset from ``base`` with exactly ``changes`` applied."""
    minimum = base.minimum_warmup
    priority = base.volume_priority
    for change in changes:
        if change.kind == 'warmup':
            minimum = max(minimum, int(change.value))
        elif change.kind == 'volume':
            priority = priority or bool(change.value)
    identity = f'{base.id}+' + ','.join(change.id for change in changes)
    return replace(base, id=identity, label=label or base.label, previous=base.id,
                   changes=tuple(changes), minimum_warmup=minimum, volume_priority=priority)


def describe(changes):
    return [dict(id=change.id, label=change.label, kind=change.kind, value=change.value)
            for change in changes]


def catalogue():
    return dict(current=CURRENT_ID, rulesets=[
        dict(id=ruleset.id, label=ruleset.label, previous=ruleset.previous,
             executable=ruleset.executable, note=ruleset.note,
             changes=describe(ruleset.changes))
        for ruleset in RULESETS.values()])
