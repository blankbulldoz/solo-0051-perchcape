import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample():
    return json.loads((EXAMPLES / 'estuary.json').read_bytes())


def ticket():
    return {'snapshot': json.loads((EXAMPLES / 'tidegate.json').read_bytes()),
            'ticket': json.loads((EXAMPLES / 'tidegate-ticket.json').read_bytes())}
