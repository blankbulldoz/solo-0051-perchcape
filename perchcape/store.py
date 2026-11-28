import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .canonical import encode
from .errors import InputError, IntegrityError, MissingError


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, kind, key):
        if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
            raise InputError('证据标识必须为 64 位十六进制摘要')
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

    def keys(self, kind):
        return sorted(path.stem for path in (self.directory / kind).glob('*.json')
                      if re.fullmatch('[a-f0-9]{64}', path.stem))

    def named_path(self, kind, key):
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', key):
            raise InputError('记录标识只能包含字母、数字、点、下划线与连字符')
        return self.directory / kind / f'{key}.json'

    def named_get(self, kind, key):
        path = self.named_path(kind, key)
        try:
            return json.loads(path.read_bytes())
        except FileNotFoundError as exc:
            raise MissingError(f'找不到 {key}') from exc
        except (ValueError, UnicodeError) as exc:
            raise IntegrityError(f'记录 {key} 内容无法解析') from exc

    def named_put(self, kind, key, value):
        path = self.named_path(kind, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = encode(value)
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temporary = Path(temp.name)
            try:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                os.replace(temporary, path)
                if os.name == 'posix':
                    directory = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            finally:
                temporary.unlink(missing_ok=True)

    def named_keys(self, kind):
        folder = self.directory / kind
        if not folder.exists():
            return []
        return sorted(path.stem for path in folder.glob('*.json')
                      if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', path.stem))
