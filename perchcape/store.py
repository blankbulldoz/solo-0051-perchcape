import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .canonical import encode
from .errors import InputError, IntegrityError, MissingError


KEY_PATTERN = re.compile('[a-f0-9]{64}')


def check_key(key):
    if not isinstance(key, str) or not re.fullmatch(KEY_PATTERN, key):
        raise InputError('证据标识必须为 64 位十六进制摘要')


class FileStore:
    """原始文件证据目录：每个证据一份 {kind}/{id}.json。

    迁移期间保持只读语义（写入方法仍可用，便于旧值班台与回退），
    迁移工具只扫描本目录、绝不修改其中任何文件。
    """

    def __init__(self, directory):
        self.directory = Path(directory)

    @property
    def backend(self):
        return 'file'

    def path(self, kind, key):
        check_key(key)
        return self.directory / kind / f'{key}.json'

    def get(self, kind, key):
        path = self.path(kind, key)
        try:
            return json.loads(path.read_bytes())
        except FileNotFoundError as exc:
            raise MissingError(f'找不到 {key}') from exc
        except (ValueError, UnicodeError) as exc:
            raise IntegrityError(f'证据 {key} 内容无法解析') from exc

    def put(self, kind, key, value):
        path = self.path(kind, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = encode(value)
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temporary = Path(temp.name)
            try:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    if path.read_bytes() != data:
                        raise IntegrityError(f'证据 {key} 与现存内容不同')
                if os.name == 'posix':
                    directory = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            finally:
                temporary.unlink(missing_ok=True)

    def link(self, rehearsal_id, snapshot_id):
        # 文件目录通过证据内容中的引用维持关联，无需额外索引。
        check_key(rehearsal_id)
        check_key(snapshot_id)

    def keys(self, kind):
        return sorted(path.stem for path in (self.directory / kind).glob('*.json')
                      if re.fullmatch(KEY_PATTERN, path.stem))

    def meta(self):
        return {'backend': 'file', 'path': str(self.directory), 'evidence': {
            kind: len(self.keys(kind)) for kind in ('snapshots', 'rehearsals')}}

    def close(self):
        pass


# 向后兼容：基线代码与文档中的 Store 名称保持可用。
Store = FileStore
