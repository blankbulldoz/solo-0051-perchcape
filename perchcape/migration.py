"""文件证据目录到 SQLite 的在线迁移。

约束：
- 旧目录只读：迁移器只扫描文件，绝不移动、改写或删除旧证据，旧值班台可继续下载。
- 内容身份不变：逐条重算 SHA-256 指纹并与文件名核对，不一致即列入待修，不入库。
- 共享快照不丢：以内容为主键 upsert，多个预演引用同一快照只存一份；引用关系单独登记。
- 中断可续：每条证据独立提交并记录处置结果，重跑时已迁条目跳过，结果与一次跑完相同。
- 悬挂可识别：预演引用的原始快照缺失时档案仍迁入、可下载，但标记为不可复演。
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from .canonical import fingerprint
from .errors import IntegrityError, MissingError
from .sqlite_store import SqliteStore
from .store import KEY_PATTERN, FileStore


@dataclass
class MigrationReport:
    source_dir: str
    target_db: str
    run_id: int | None = None
    migrated: dict = field(default_factory=lambda: {'snapshots': [], 'rehearsals': []})
    skipped: dict = field(default_factory=lambda: {'snapshots': [], 'rehearsals': []})
    repair: list = field(default_factory=list)
    not_replayable: list = field(default_factory=list)
    shared_snapshots: list = field(default_factory=list)
    interrupted: bool = False

    def summary(self):
        return {
            'source_dir': self.source_dir,
            'target_db': self.target_db,
            'run_id': self.run_id,
            'migrated': {kind: len(ids) for kind, ids in self.migrated.items()},
            'skipped_already_present': {kind: len(ids) for kind, ids in self.skipped.items()},
            'needs_repair': len(self.repair),
            'not_replayable': len(self.not_replayable),
            'shared_snapshots': self.shared_snapshots,
            'interrupted': self.interrupted,
        }

    def as_dict(self):
        return {'summary': self.summary(), 'migrated': self.migrated,
                'skipped_already_present': self.skipped, 'needs_repair': self.repair,
                'not_replayable': self.not_replayable}


def _scan_files(directory, kind):
    """枚举旧目录中 {kind}/*.json，区分合法命名与可疑文件。"""
    folder = Path(directory) / kind
    entries = []
    if not folder.exists():
        return entries
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix != '.json':
            continue
        entries.append(path)
    return entries


def _load_legacy(path):
    """读取并校验一份旧证据，返回 (key, value)；损坏时抛 IntegrityError。"""
    key = path.stem
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
    except (OSError, ValueError, UnicodeError) as exc:
        raise IntegrityError(f'{path.name} 无法解析：{exc}') from exc
    if not KEY_PATTERN.fullmatch(key):
        raise IntegrityError(f'{path.name} 文件名不是 64 位十六进制摘要')
    actual = fingerprint(value)
    if actual != key:
        raise IntegrityError(f'{path.name} 内容摘要 {actual} 与文件名不一致')
    return key, value


def migrate(source_dir, target_dir, fail_after=None):
    """执行迁移，返回 MigrationReport。

    fail_after 仅用于演练中断：成功迁入指定条数后抛 KeyboardInterrupt 风格异常，
    已提交的证据保留，重跑可续。
    """
    source = Path(source_dir)
    if not source.exists():
        raise FileNotFoundError(f'旧档案目录不存在：{source}')
    target = Path(target_dir)
    store = SqliteStore(target / 'evidence.sqlite3')
    report = MigrationReport(str(source), str(store.path))
    run_id = store.begin_run(source)
    report.run_id = run_id
    migrated_count = 0
    # 先迁快照，再迁预演；任意阶段中断后重跑均幂等。
    try:
        for kind in ('snapshots', 'rehearsals'):
            for path in _scan_files(source, kind):
                try:
                    key, value = _load_legacy(path)
                except IntegrityError as exc:
                    detail = str(exc)
                    store.record_counter(run_id, kind, path.stem, 'repair', detail)
                    report.repair.append({'kind': kind, 'file': path.name,
                                          'id': path.stem if KEY_PATTERN.fullmatch(path.stem) else None,
                                          'reason': detail})
                    continue
                existing = _already_present(store, kind, key)
                if existing:
                    # 重复迁入：身份与内容已存在则跳过，绝不改写。
                    store.record_counter(run_id, kind, key, 'skipped', 'already_present')
                    report.skipped[kind].append(key)
                else:
                    store.put(kind, key, value, source='migration')
                    store.record_counter(run_id, kind, key, 'migrated', str(path))
                    report.migrated[kind].append(key)
                    migrated_count += 1
                if kind == 'rehearsals':
                    snapshot_id = value.get('inputs', {}).get('snapshot')
                    if isinstance(snapshot_id, str) and KEY_PATTERN.fullmatch(snapshot_id):
                        store.link(key, snapshot_id)
                        if not _already_present(store, 'snapshots', snapshot_id):
                            entry = {'rehearsal': key, 'missing_snapshot': snapshot_id}
                            if entry not in report.not_replayable:
                                report.not_replayable.append(entry)
                                # 独立 kind，避免覆盖同证据的 migrated 审计行。
                                store.record_counter(
                                    run_id, 'rehearsal_refs', key, 'not_replayable', snapshot_id)
                if fail_after is not None and migrated_count >= fail_after:
                    raise _MigrationInterrupt(fail_after)
        report.shared_snapshots = _shared_snapshots(store)
        store.finish_run(run_id, 'completed')
    except _MigrationInterrupt as exc:
        report.interrupted = True
        store.finish_run(run_id, 'interrupted')
        store.record_counter(run_id, 'control', f'run-{run_id}', 'interrupted', str(exc))
    return report


class _MigrationInterrupt(RuntimeError):
    def __init__(self, count):
        super().__init__(f'演练中断：已迁入 {count} 条')
        self.count = count


def _already_present(store, kind, key):
    try:
        store.get(kind, key)
        return True
    except MissingError:
        return False


def _shared_snapshots(store):
    counts = {}
    for _, snapshot_id in store.refs():
        counts[snapshot_id] = counts.get(snapshot_id, 0) + 1
    return sorted({'snapshot': key, 'rehearsals': n} for key, n in counts.items() if n > 1)


def verify_parity(source_dir, store):
    """对比旧文件目录与 SQLite 的身份集合，给出可迁/待修/可回退范围。"""
    legacy = FileStore(source_dir)
    result = {'file_ids': {}, 'sqlite_ids': {}, 'identical': {}, 'missing_in_sqlite': {},
              'extra_in_sqlite': {}, 'unparseable_files': {}}
    for kind in ('snapshots', 'rehearsals'):
        file_keys, bad = set(), []
        for path in _scan_files(source_dir, kind):
            try:
                key, _ = _load_legacy(path)
                file_keys.add(key)
            except IntegrityError as exc:
                bad.append({'file': path.name, 'reason': str(exc)})
        sqlite_keys = set(store.keys(kind))
        result['file_ids'][kind] = sorted(file_keys)
        result['sqlite_ids'][kind] = sorted(sqlite_keys)
        result['identical'][kind] = sorted(file_keys & sqlite_keys)
        result['missing_in_sqlite'][kind] = sorted(file_keys - sqlite_keys)
        result['extra_in_sqlite'][kind] = sorted(sqlite_keys - file_keys)
        result['unparseable_files'][kind] = bad
    result['all_valid_identities_preserved'] = all(
        not result['missing_in_sqlite'][kind] for kind in ('snapshots', 'rehearsals'))
    return result
