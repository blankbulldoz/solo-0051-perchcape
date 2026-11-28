"""Generate the source-boundary proof fixtures from examples/estuary.json.

Run from the repository root:

    python3 tools/make_source_fixtures.py

The four fixtures demonstrate which intake responsibility owns each outcome:

* ``reorder.json``       — same content, shuffled lists; normalization keeps the
                           fingerprint identical;
* ``recreation.json``    — same node name with a new UID; lineage keeps the
                           real object change and classifies it ``replaced``;
* ``team_b_equivalent.json`` — team-b shape that the adapter converts to the
                           same Schema 1 content, proving conversion does not
                           decide the fingerprint;
* ``team_b_rejected.json``   — payload the source adapter refuses, with an
                           error attributable to the collecting source.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples' / 'estuary.json'
OUT = ROOT / 'examples' / 'sources'


def main():
    original = json.loads(EXAMPLE.read_bytes())
    OUT.mkdir(parents=True, exist_ok=True)

    reordered = dict(original)
    for kind in ('nodes', 'workloads', 'pods', 'volumes', 'budgets'):
        reordered[kind] = list(reversed(original[kind]))
    (OUT / 'reorder.json').write_text(
        json.dumps(reordered, ensure_ascii=False, indent=2) + '\n')

    recreated = json.loads(json.dumps(original))
    recreated['nodes'][0]['uid'] = 'node-gull-ink-recreated-2'
    (OUT / 'recreation.json').write_text(
        json.dumps(recreated, ensure_ascii=False, indent=2) + '\n')

    team_b = {
        'source': 'team-b-collector',
        'cluster': {
            'format_version': 2,
            'snapshot': {
                key: value for key, value in original.items()
                if key != 'nodes'
            } | {
                'nodes': [
                    {('node_id' if key == 'uid' else key): value
                     for key, value in node.items()}
                    for node in original['nodes']
                ]
            },
        },
    }
    (OUT / 'team_b_equivalent.json').write_text(
        json.dumps(team_b, ensure_ascii=False, indent=2) + '\n')

    rejected = json.loads(json.dumps(team_b))
    rejected['cluster'].pop('format_version')
    (OUT / 'team_b_rejected.json').write_text(
        json.dumps(rejected, ensure_ascii=False, indent=2) + '\n')

    print('wrote', *(p.name for p in sorted(OUT.glob('*.json'))))


if __name__ == '__main__':
    main()
