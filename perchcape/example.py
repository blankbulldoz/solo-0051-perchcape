import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def load(name):
    return json.loads((EXAMPLES / f'{name}.json').read_bytes())


def sample():
    return load('estuary')
