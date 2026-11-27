import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample():
    return json.loads((EXAMPLES / 'estuary.json').read_bytes())


def rescue_sample():
    return dict(snapshot=json.loads((EXAMPLES / 'headland.json').read_bytes()),
                catalog_doc=json.loads((EXAMPLES / 'headland-catalog.json').read_bytes()),
                waves=[dict(nodes=['bay-east'], wait=0)])
