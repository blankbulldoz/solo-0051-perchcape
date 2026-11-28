import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample():
    return json.loads((EXAMPLES / 'estuary.json').read_bytes())


def crossover():
    return json.loads((EXAMPLES / 'crossover.json').read_bytes())
