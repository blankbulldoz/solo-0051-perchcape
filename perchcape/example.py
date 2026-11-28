import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def sample():
    return json.loads((EXAMPLES / 'estuary.json').read_bytes())


def resume_sample():
    """A re-sample of the same cluster after the first waves partly ran."""
    return json.loads((EXAMPLES / 'estuary-resume.json').read_bytes())
