"""Partial corrections (withdrawals and re-assertions) against a frozen parent snapshot."""
from dataclasses import dataclass, field

from . import snapshot
from .canonical import fingerprint
from .errors import InputError
from .fields import array, obj, text

MODE = 'partial'


@dataclass(frozen=True)
class Correction:
    base: str
    base_snapshot: snapshot.Snapshot = field(repr=False, compare=False)
    label: str = ''
    withdraw: dict = field(default_factory=dict, compare=False)
    assert_: dict = field(default_factory=dict, compare=False)

    @property
    def overlay(self):
        return dict(withdraw=self.withdraw, assert_=self.assert_)

    @property
    def changes(self):
        old = {kind: self.base_snapshot.by(kind) for kind in snapshot.KINDS}
        rows = []
        for kind in snapshot.KINDS:
            for key in self.withdraw[kind]:
                rows.append(dict(kind=kind, key=key, operation='withdraw', before=old[kind][key]))
            for item in self.assert_[kind]:
                key = snapshot.object_key(kind, item)
                rows.append(dict(kind=kind, key=key, operation='assert', before=old[kind].get(key)))
        return sorted(rows, key=lambda row: (row['kind'], row['key']))

    @property
    def content(self):
        return dict(mode=MODE, base=self.base, label=self.label, overlay=self.overlay,
                    changes=self.changes)

    @property
    def id(self):
        # Content includes the label: archiving a retried submission stores identical bytes,
        # and a relabelled correction stays a distinct record even with the same object edits.
        return fingerprint(self.content)

    def apply(self):
        return snapshot.apply_overlay(self.base_snapshot, self.overlay)


def replay(base, content):
    """Rebuild a correction from its stored content, so archives stay self-describing."""
    overlay = content['overlay']
    return Correction(base=content['base'], base_snapshot=base, label=content['label'],
                      withdraw={kind: list(overlay['withdraw'][kind]) for kind in snapshot.KINDS},
                      assert_={kind: list(overlay['assert_'][kind]) for kind in snapshot.KINDS})


def _withdraw(kind, raw):
    return text(raw, f'{kind} 撤回对象键')


def _assert(kind, raw):
    return snapshot.COLLECTIONS[kind][0](obj(raw, f'{kind} 补订对象'))


def _section(raw, name):
    value = raw.get(name, {})
    return obj(value, f'更正 {name}')


def read(base, raw):
    if not isinstance(raw, dict):
        raise InputError('更正必须是对象')
    if not set(raw) <= {'label', 'withdraw', 'assert'}:
        raise InputError('更正只接受 label、withdraw 与 assert')
    label = text(raw.get('label'), '更正标记')
    removed = _section(raw, 'withdraw')
    added = _section(raw, 'assert')
    unknown = (set(removed) | set(added)) - set(snapshot.KINDS)
    if unknown:
        raise InputError(f'更正引用未知对象类别 {", ".join(sorted(unknown))}')

    withdraw = {}
    for kind in snapshot.KINDS:
        keys = [_withdraw(kind, entry) for entry in array(removed.get(kind, []), f'{kind} 撤回')]
        if len(keys) != len(set(keys)):
            raise InputError(f'{kind} 撤回含重复对象')
        missing = sorted(set(keys) - base.by(kind).keys())
        if missing:
            raise InputError(f'父快照中没有可撤回的 {kind} 对象 {", ".join(missing)}')
        withdraw[kind] = sorted(keys)

    assert_ = {}
    for kind in snapshot.KINDS:
        present = [_assert(kind, entry) for entry in array(added.get(kind, []), f'{kind} 补订')]
        keys = [snapshot.object_key(kind, item) for item in present]
        if len(keys) != len(set(keys)):
            raise InputError(f'{kind} 补订含重复对象')
        overlap = sorted(set(keys) & set(withdraw[kind]))
        if overlap:
            raise InputError(f'{kind} 对象 {", ".join(overlap)} 不能同时撤回和补订')
        unchanged = sorted(key for key, item in zip(keys, present) if base.by(kind).get(key) == item)
        if unchanged:
            raise InputError(f'{kind} 对象 {", ".join(unchanged)} 与父快照相同，未构成更正')
        assert_[kind] = sorted(present, key=lambda item: snapshot.object_key(kind, item))

    if not any(withdraw[kind] or assert_[kind] for kind in snapshot.KINDS):
        raise InputError('更正至少需要撤回或补订一个对象')

    return Correction(base=base.id, base_snapshot=base, label=label,
                      withdraw=withdraw, assert_=assert_)
