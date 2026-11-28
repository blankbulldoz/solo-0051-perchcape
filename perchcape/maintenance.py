"""Evidence maintenance: inventory, verification, export, restore, resume.

Every read-only operation here only reads. Every repair reports what it
changed. Published bytes are never rewritten under their original name, so
content identity cannot drift silently.
"""

import json
import os
import shutil
import stat
import time
from pathlib import Path

from . import RULESET, rehearsal
from .canonical import encode, fingerprint
from .errors import InputError, IntegrityError, MissingError, StateUnavailable
from .journal import Journal
from .store import KINDS, KEY, QUARANTINE, TEMP_PREFIX, Store


def _object(value, field):
    if not isinstance(value, dict):
        raise InputError(f'{field} 必须是对象')
    return value


def _member(item, field):
    value = _object(item, field)
    key, data = value.get('id'), value.get('value')
    if not isinstance(key, str) or not isinstance(data, dict):
        raise InputError(f'{field} 必须含 id 与 value')
    return key, data


def _mode(path):
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None


def _permission_detail(path):
    return f'{path} 不可读，请修复属主或权限'


def _reason(path):
    """Why a file in an evidence folder is not a published record."""
    if path.name.startswith(TEMP_PREFIX):
        return 'fragment'
    if not path.name.endswith('.json') or not KEY.fullmatch(path.stem):
        return 'unrecognised'
    try:
        payload = json.loads(path.read_bytes())
    except PermissionError:
        return 'unreadable'
    except (OSError, ValueError, UnicodeError):
        return 'short'
    if fingerprint(payload) != path.stem:
        return 'mismatch'
    return None


class Maintenance:
    def __init__(self, store):
        self.store = store
        self.journal = Journal(store.directory)

    # -- inventory ---------------------------------------------------------

    def inventory(self):
        root = self.store.directory
        folders = {}
        for kind in KINDS:
            folder = root / kind
            published, fragments, quarantined = [], [], []
            if folder.is_dir():
                for path in sorted(folder.iterdir()):
                    entry = dict(name=path.name, size=path.stat().st_size, mode=_mode(path))
                    reason = _reason(path)
                    if reason is None:
                        published.append(dict(key=path.stem, size=entry['size'],
                                              mode=entry['mode']))
                    elif reason == 'unreadable':
                        entry['reason'] = str(_permission_detail(path))
                        quarantined.append(entry)
                    elif reason == 'fragment':
                        fragments.append(entry)
                    else:
                        entry['reason'] = reason
                        quarantined.append(entry)
            folders[kind] = dict(path=str(folder), published=published,
                                 fragments=fragments, quarantined=quarantined)
        entries, malformed, unreadable = self.journal.entries()
        quarantine = root / QUARANTINE
        held = sorted(path.name for path in quarantine.iterdir()
                      if path.is_file()) if quarantine.is_dir() else []
        return {
            'directory': str(root),
            'exists': root.is_dir(),
            'folders': folders,
            'journal': dict(path=str(self.journal.path), entries=len(entries),
                            malformed=malformed, unreadable=unreadable,
                            pending=self.journal.pending(),
                            last=entries[-1] if entries else None),
            'quarantine': dict(path=str(quarantine), files=held),
            'snapshots': self.store.keys('snapshots'),
            'rehearsals': self.store.keys('rehearsals'),
        }

    # -- verification ------------------------------------------------------

    def verify(self, kind=None, key=None):
        problems, checked = [], []
        kinds = [kind] if kind else list(KINDS)
        for current in kinds:
            if current not in KINDS:
                raise InputError(f'未知证据类别 {current}')
            keys = [key] if key else self.store.keys(current)
            for identifier in keys:
                try:
                    payload = self.store.get(current, identifier)
                except MissingError:
                    problems.append(dict(kind=current, key=identifier, problem='missing'))
                    continue
                except StateUnavailable as exc:
                    problems.append(dict(kind=current, key=identifier,
                                         problem=str(exc), code='unreadable'))
                    continue
                except IntegrityError as exc:
                    problems.append(dict(kind=current, key=identifier, problem=str(exc)))
                    continue
                if fingerprint(payload) != identifier:
                    problems.append(dict(kind=current, key=identifier, problem='内容摘要不符'))
                    continue
                if current == 'rehearsals':
                    source = (payload.get('inputs') or {}).get('snapshot')
                    if not isinstance(source, str) or source not in self.store.keys('snapshots'):
                        problems.append(dict(kind=current, key=identifier,
                                             problem='缺少原快照', snapshot=source))
                        continue
                checked.append(dict(kind=current, key=identifier))
        return dict(ok=not problems, checked=checked, problems=problems,
                    counts={current: len(self.store.keys(current)) for current in KINDS})

    def replays(self, archive):
        matches, mismatches, unreadable = [], [], []
        for identifier in self.store.keys('rehearsals'):
            try:
                record = archive.get(identifier)
            except MissingError:
                unreadable.append(dict(key=identifier, error='缺少档案'))
                continue
            except IntegrityError as exc:
                unreadable.append(dict(key=identifier, error=str(exc)))
                continue
            try:
                replay = archive.replay(identifier)
            except MissingError:
                unreadable.append(dict(key=identifier, error='缺少原快照'))
                continue
            except IntegrityError as exc:
                mismatches.append(dict(key=identifier, error=str(exc), ruleset=record['inputs']['ruleset']))
                continue
            if replay['matches']:
                matches.append(dict(key=identifier, ruleset=record['inputs']['ruleset']))
            else:
                mismatches.append(dict(key=identifier, error='复算结果与历史不同',
                                       ruleset=record['inputs']['ruleset']))
        return dict(matches=len(matches), mismatches=mismatches, unreadable=unreadable)

    # -- export ------------------------------------------------------------

    def export(self, identifiers):
        if not isinstance(identifiers, list) or not identifiers:
            raise InputError('请选择至少一个预演档案')
        if len(identifiers) != len(set(identifiers)):
            raise InputError('预演标识不能重复')
        records, snapshots = {}, {}
        for identifier in identifiers:
            if not isinstance(identifier, str):
                raise InputError('预演标识必须是字符串')
            try:
                payload = self.store.get('rehearsals', identifier)
            except MissingError as exc:
                raise MissingError(f'找不到预演 {identifier}') from exc
            if fingerprint(payload) != identifier:
                raise IntegrityError(f'预演 {identifier} 内容摘要不符')
            source = (payload.get('inputs') or {}).get('snapshot')
            try:
                base = self.store.get('snapshots', source)
            except MissingError as exc:
                raise IntegrityError(f'预演 {identifier} 缺少原快照 {source}') from exc
            if fingerprint(base) != source:
                raise IntegrityError(f'快照 {source} 内容摘要不符')
            records[identifier] = payload
            snapshots[source] = base
        return {
            'kind': 'perchcape-evidence',
            'version': 1,
            'ruleset': RULESET,
            'exported': dict(snapshots=len(snapshots), rehearsals=len(records)),
            'snapshots': [dict(id=key, value=snapshots[key]) for key in sorted(snapshots)],
            'rehearsals': [dict(id=key, value=records[key]) for key in sorted(records)],
        }

    # -- restore -----------------------------------------------------------

    def restore(self, payload, source='import'):
        value = _object(payload, '备份')
        if value.get('kind') != 'perchcape-evidence' or value.get('version') != 1:
            raise InputError('备份格式必须是 perchcape-evidence 版本 1')
        snapshots = value.get('snapshots')
        rehearsals = value.get('rehearsals')
        if not isinstance(snapshots, list) or not snapshots:
            raise InputError('备份缺少快照集合')
        if not isinstance(rehearsals, list) or not rehearsals:
            raise InputError('备份缺少预演集合')
        counts = dict(snapshots=0, rehearsals=0, unchanged=0)
        for item in snapshots:
            key, data = _member(item, '快照')
            if fingerprint(data) != key:
                raise IntegrityError(f'备份里的快照 {key} 与内容摘要不符')
            outcome = self._restore_one('snapshots', key, data, source)
            counts['snapshots' if outcome == 'written' else 'unchanged'] += 1
        problems = []
        for item in rehearsals:
            key, data = _member(item, '预演')
            if fingerprint(data) != key:
                raise IntegrityError(f'备份里的预演 {key} 与内容摘要不符')
            base = (data.get('inputs') or {}).get('snapshot')
            if not isinstance(base, str) or base not in self.store.keys('snapshots'):
                problems.append(dict(kind='rehearsals', key=key,
                                     problem='缺少原快照', snapshot=base))
                continue
            outcome = self._restore_one('rehearsals', key, data, source)
            counts['rehearsals' if outcome == 'written' else 'unchanged'] += 1
        self.journal.append(dict(op='restore', key=source, phase='end',
                                 outcome='committed',
                                 detail=dict(counts=counts, problems=len(problems))))
        return dict(restored=counts, problems=problems, source=source)

    def _restore_one(self, kind, key, data, source):
        path = self.store.path(kind, key)
        if path.exists():
            if path.read_bytes() == encode(data):
                self.store.repair_modes()
                return 'unchanged'
            raise IntegrityError(f'备份中的 {kind}/{key} 与现存文件内容不同；'
                                 '拒绝覆盖既有历史，请先核对来源')
        self.store.put(kind, key, data)
        self.journal.append(dict(op=f'import-{kind}', key=key, phase='end',
                                 outcome='committed', detail=dict(source=source)))
        return 'written'

    # -- restart / recovery ------------------------------------------------

    def resume(self, archive):
        """Report unfinished journal work and whether stored evidence is usable.

        Nothing is invented: each unfinished request is deterministic, so
        repeating it either publishes the same identifier or fails on the same
        input error.
        """
        pending = self.journal.pending()
        verified = self.verify()
        replayed = self.replays(archive)
        return dict(pending=pending, verified=verified, replays=replayed,
                    guidance=[dict(op=entry['op'], key=entry['key'],
                                   action=self._resume_action(entry['op'], entry['key']))
                              for entry in pending])

    @staticmethod
    def _resume_action(op, key):
        if op == 'rehearsal':
            return f'以原快照 {key[:12]} 与同一波次重新 POST rehearsals，可得同一档案标识'
        if op == 'snapshot':
            return f'重新 POST snapshots 同一规范化输入，可得同一快照 {key[:12]}'
        return '核对已发布证据；如缺失，按原输入重放该请求'

    def clean(self, destination=None):
        """Move everything that is not a valid published record aside.

        Published records are never moved: a readable file whose name and
        content digest agree is evidence and stays where it is. Fragments,
        short files, and files with a digest in the name but different bytes
        are moved to quarantine with their reason in the name.
        """
        target = Path(destination).expanduser() if destination else self.store.directory / QUARANTINE
        target.mkdir(parents=True, exist_ok=True)
        moved = []
        for kind in KINDS:
            folder = self.store.directory / kind
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                if not path.is_file() or path.is_symlink():
                    continue
                reason = _reason(path)
                if reason is None:
                    continue
                name = f'{kind}-{reason}-{time.time_ns()}-{path.name.lstrip(".")}'
                shutil.move(str(path), str(target / name))
                moved.append(dict(kind=kind, name=path.name, reason=reason,
                                  to=str(target / name)))
        return dict(moved=moved, quarantine=str(target))
