import errno
import json
import os
import re
import stat
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from .canonical import encode, fingerprint
from .errors import InputError, IntegrityError, MissingError, StateUnavailable


KEY = re.compile('[a-f0-9]{64}')
KINDS = ('snapshots', 'rehearsals')
TEMP_PREFIX = '.perchcape-tmp-'
QUARANTINE = 'quarantine'
FILE_MODE = 0o644
DIR_MODE = 0o755
STALE_SECONDS = 900
HARDLINK_UNSUPPORTED = {errno.EPERM, errno.EXDEV, errno.EMLINK}
for _name in ('EOPNOTSUPP', 'ENOTSUP'):
    if hasattr(errno, _name):
        HARDLINK_UNSUPPORTED.add(getattr(errno, _name))


def _chmod(path, mode):
    """Repair a permission bit when possible; crossing owners is not fatal."""
    try:
        if stat.S_IMODE(path.stat().st_mode) != mode:
            os.chmod(path, mode)
    except OSError:
        pass


class Store:
    """Content-addressed evidence under one explicit directory.

    Published file names are the SHA-256 of the encoded payload. Every write
    lands in a private temporary name first, is flushed and synced, and is
    then published under its final name. An interrupted run can leave a
    temporary fragment, never a shortened file under a final name.

    Files are created 0644 and directories 0755 so that a later process --
    another container image or an operator with another UID -- can consume the
    same history. The store never falls back to a user-, home- or cwd-derived
    directory: an inaccessible directory raises ``StateUnavailable`` and the
    operator has to repair ownership instead of silently starting a second
    history.
    """

    def __init__(self, directory, file_mode=FILE_MODE, dir_mode=DIR_MODE,
                 stale_seconds=STALE_SECONDS):
        self.directory = Path(directory).expanduser()
        self.file_mode = file_mode
        self.dir_mode = dir_mode
        self.stale_seconds = stale_seconds

    def path(self, kind, key):
        if kind not in KINDS:
            raise InputError('证据类别不存在')
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise InputError('证据标识必须为 64 位十六进制摘要')
        return self.directory / kind / f'{key}.json'

    def ensure(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StateUnavailable(
                f'状态目录 {self.directory} 无法创建：{exc}。'
                '请先由部署步骤创建并授权该目录；栖岬不会回退到其他目录。') from exc
        _chmod(self.directory, self.dir_mode)
        for kind in KINDS:
            folder = self.directory / kind
            try:
                folder.mkdir(exist_ok=True)
            except FileExistsError:
                pass
            except OSError as exc:
                raise StateUnavailable(
                    f'状态目录中的 {folder} 无法创建：{exc}。'
                    '请核对该目录的属主和权限，不要改用另一路径。') from exc
            _chmod(folder, self.dir_mode)
        # Probing the root and both evidence folders catches a sub-directory
        # that a previous identity left read-only, before any request arrives.
        self.access()
        for kind in KINDS:
            self.access(self.directory / kind)
        self.repair_modes()
        self.prune()

    def repair_modes(self):
        """Make existing evidence readable by other identities when allowed."""
        for kind in KINDS:
            folder = self.directory / kind
            if not folder.is_dir():
                continue
            for path in folder.glob('*.json'):
                if KEY.fullmatch(path.stem):
                    _chmod(path, self.file_mode)

    def prune(self):
        """Remove only our own abandoned temporary fragments, never evidence.

        A fragment is adopted only after the grace period, so a concurrent
        writer's in-flight file is never deleted.
        """
        now = time.time()
        for folder in (self.directory,) + tuple(self.directory / kind for kind in KINDS):
            if not folder.is_dir():
                continue
            for path in folder.glob(f'{TEMP_PREFIX}*'):
                try:
                    if path.is_file() and now - path.stat().st_mtime > self.stale_seconds:
                        path.unlink()
                except OSError:
                    continue

    def access(self, folder=None):
        target = folder or self.directory
        probe = target / f'{TEMP_PREFIX}probe-{os.getpid()}-{time.time_ns()}'
        try:
            with open(probe, 'xb') as handle:
                handle.write(b'{}')
            probe.unlink()
        except OSError as exc:
            raise StateUnavailable(
                f'状态目录 {target} 不可写：{exc}。'
                '请由同一运行身份或共享组修复属主/权限；'
                '不要创建同名的第二个目录，否则会形成互不相认的历史。') from exc

    def get(self, kind, key):
        path = self.path(kind, key)
        return self.read(path, key, missing_message=f'找不到 {key}')

    def read(self, path, key, missing_message=None):
        """Read one evidence file, distinguishing absent from unreadable."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError as exc:
            raise MissingError(missing_message or f'找不到 {key}') from exc
        except PermissionError as exc:
            raise StateUnavailable(
                f'证据 {key} 属于另一身份或权限不足：{path}。'
                '请修复属主/权限后重试；栖岬不会把不可读的证据当作不存在。') from exc
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise IntegrityError(f'证据 {key} 内容无法解析') from exc

    def put(self, kind, key, value):
        self.path(kind, key)
        data = encode(value)
        self.publish(self.path(kind, key), data)

    def publish(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        _chmod(path.parent, self.dir_mode)
        with NamedTemporaryFile(dir=path.parent, prefix=TEMP_PREFIX, delete=False) as temp:
            temporary = Path(temp.name)
            try:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
            except BaseException:
                temp.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.chmod(temporary, self.file_mode)
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != data:
                    raise IntegrityError(f'证据 {path.stem} 与现存内容不同')
                _chmod(path, self.file_mode)
            except OSError as exc:
                if exc.errno not in HARDLINK_UNSUPPORTED:
                    raise
                if path.exists():
                    if path.read_bytes() != data:
                        raise IntegrityError(f'证据 {path.stem} 与现存内容不同')
                    _chmod(path, self.file_mode)
                else:
                    os.replace(temporary, path)
            self._sync(path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def _sync(self, directory):
        if os.name != 'posix':
            return
        try:
            handle = os.open(directory, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(handle)
        finally:
            os.close(handle)

    def keys(self, kind):
        folder = self.directory / kind
        if not folder.is_dir():
            return []
        return sorted(path.stem for path in folder.glob('*.json')
                      if KEY.fullmatch(path.stem))

    def has_evidence(self):
        return any(self.keys(kind) for kind in KINDS)
