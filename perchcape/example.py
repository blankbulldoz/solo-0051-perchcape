import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample():
    return json.loads((EXAMPLES / 'estuary.json').read_bytes())


def observations():
    return json.loads((EXAMPLES / 'tidewatch-observations.json').read_bytes())
