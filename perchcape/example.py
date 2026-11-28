import json
from pathlib import Path

from .errors import MissingError


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample(name='estuary'):
    path = EXAMPLES / f'{name}.json'
    if not path.is_file():
        raise MissingError(f'示例 {name} 不存在')
    return json.loads(path.read_bytes())
