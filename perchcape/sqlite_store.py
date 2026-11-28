"""SQLite 证据存储，内容身份仍为规范化 JSON 的 SHA-256 摘要。

与 FileStore 实现同一接口，迁移后所有快照 ID 与预演 ID 保持不变。
WAL 模式支持多个值班进程并发只读；写入采用 INSERT OR IGNORE 配合
内容复核，保证重复迁入与中断重启不会改写任何既有身份。
"""
import json
import sqlite3
import threading
from pathlib import Path

from .canonical import encode, fingerprint
from .errors import IntegrityError, MissingError
from .store import check_key


SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'live',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS evidence_refs (
    rehearsal_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY (rehearsal_id, snapshot_id)
);
CREATE TABLE IF NOT EXISTS migration_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    source_dir TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS migration_counters (
    run_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, kind, id)
);
"""

KINDS = ('snapshots', 'rehearsals')


class SqliteStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._init_schema()

    @property
    def backend(self):
        return 'sqlite'

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('PRAGMA synchronous=NORMAL')
        connection.execute('PRAGMA busy_timeout=30000')
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    def _db(self):
        connection = getattr(self._local, 'connection', None)
        if connection is None:
            connection = self._connect()
            self._local.connection = connection
        return connection

    def _init_schema(self):
        # executescript 自身在隐式事务中原子执行 DDL，autocommit 模式下无需手动 BEGIN。
        with self._lock:
            self._db().executescript(SCHEMA)

    def get(self, kind, key):
        check_key(key)
        row = self._db().execute(
            'SELECT payload FROM evidence WHERE kind = ? AND id = ?', (kind, key)).fetchone()
        if row is None:
            raise MissingError(f'找不到 {key}')
        try:
            return json.loads(row['payload'])
        except (ValueError, UnicodeError) as exc:
            raise IntegrityError(f'证据 {key} 内容无法解析') from exc

    def put(self, kind, key, value, source='live'):
        check_key(key)
        data = encode(value)
        if fingerprint(json.loads(data)) != key:
            raise IntegrityError(f'证据 {key} 与写入内容摘要不同')
        payload = data.decode('utf-8')
        with self._lock:
            connection = self._db()
            connection.execute('BEGIN IMMEDIATE')
            try:
                row = connection.execute(
                    'SELECT payload FROM evidence WHERE kind = ? AND id = ?', (kind, key)).fetchone()
                if row is None:
                    connection.execute(
                        'INSERT INTO evidence (kind, id, payload, source) VALUES (?, ?, ?, ?)',
                        (kind, key, payload, source))
                elif row['payload'] != payload:
                    raise IntegrityError(f'证据 {key} 与现存内容不同')
                connection.execute('COMMIT')
            except Exception:
                connection.execute('ROLLBACK')
                raise

    def link(self, rehearsal_id, snapshot_id):
        check_key(rehearsal_id)
        check_key(snapshot_id)
        with self._lock:
            connection = self._db()
            connection.execute('BEGIN IMMEDIATE')
            try:
                connection.execute(
                    'INSERT OR IGNORE INTO evidence_refs (rehearsal_id, snapshot_id) VALUES (?, ?)',
                    (rehearsal_id, snapshot_id))
                connection.execute('COMMIT')
            except Exception:
                connection.execute('ROLLBACK')
                raise

    def keys(self, kind):
        rows = self._db().execute(
            'SELECT id FROM evidence WHERE kind = ? ORDER BY id', (kind,)).fetchall()
        return [row['id'] for row in rows]

    def refs(self):
        rows = self._db().execute(
            'SELECT rehearsal_id, snapshot_id FROM evidence_refs ORDER BY rehearsal_id').fetchall()
        return [(row['rehearsal_id'], row['snapshot_id']) for row in rows]

    def begin_run(self, source_dir):
        with self._lock:
            connection = self._db()
            cur = connection.execute(
                "INSERT INTO migration_runs (started_at, source_dir, status) "
                "VALUES (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?, 'running')",
                (str(source_dir),))
            return cur.lastrowid

    def record_counter(self, run_id, kind, key, outcome, detail=''):
        with self._lock:
            self._db().execute(
                'INSERT OR REPLACE INTO migration_counters (run_id, kind, id, outcome, detail) '
                'VALUES (?, ?, ?, ?, ?)', (run_id, kind, key, outcome, detail))

    def finish_run(self, run_id, status):
        with self._lock:
            self._db().execute(
                "UPDATE migration_runs SET status = ?, finished_at = "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE run_id = ?", (status, run_id))

    def meta(self):
        connection = self._db()
        counts = {kind: 0 for kind in KINDS}
        for row in connection.execute('SELECT kind, COUNT(*) AS n FROM evidence GROUP BY kind'):
            counts[row['kind']] = row['n']
        runs = connection.execute(
            'SELECT run_id, started_at, finished_at, source_dir, status FROM migration_runs '
            'ORDER BY run_id').fetchall()
        return {'backend': 'sqlite', 'path': str(self.path), 'evidence': counts,
                'migration_runs': [dict(row) for row in runs]}

    def close(self):
        connection = getattr(self._local, 'connection', None)
        if connection is not None:
            connection.close()
            self._local.connection = None


def open_store(directory, backend='auto'):
    """按运行配置选择证据后端。

    auto：目录下已有 evidence.sqlite3 则用 SQLite，否则沿用文件目录，
    保证未迁移的值班台升级二进制后行为不变。
    """
    from .store import FileStore

    directory = Path(directory)
    db_path = directory / 'evidence.sqlite3'
    if backend == 'sqlite':
        return SqliteStore(db_path)
    if backend == 'file':
        return FileStore(directory)
    if backend == 'auto':
        return SqliteStore(db_path) if db_path.exists() else FileStore(directory)
    raise ValueError(f'未知后端 {backend}')
