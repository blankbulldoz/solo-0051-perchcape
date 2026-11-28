import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
SAMPLES = {'estuary': 'estuary.json', 'borrow': 'borrow-quay.json'}


def sample(name='estuary'):
    if name not in SAMPLES:
        raise KeyError(name)
    return json.loads((EXAMPLES / SAMPLES[name]).read_bytes())
