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

    def has(self, kind, key):
        return self.path(kind, key).is_file()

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
