"""Build the prior-shift archive that the handoff package references.

This is *not* part of the attachment package.  It stands in for the archive the
outgoing shift left behind (`.perchcape-state`), so the restore demo can show
what "fetch the evidence again by index" means: the summary-only case in the
package points here by snapshot and rehearsal id.

Usage:
    python3 handoff/tools/make_upstream.py --out handoff/upstream-state
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from handoff_common import ROOT, read_json, write_json  # noqa: E402
from legacy_fixture import LEGACY_LABEL, LEGACY_PLAN, legacy_snapshot  # noqa: E402

from perchcape.api import API  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.store import Store  # noqa: E402

# Two rehearsals the previous shift ran; only the first left a summary behind.
LEGACY_PLANS = {
    'L-sand-1': LEGACY_PLAN,
    'L-sand-ink-3': [dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=3)],
}


def build(out: Path):
    original = read_json(ROOT / 'examples' / 'estuary.json')
    out = Path(out)
    api = API(Archive(Store(out)))
    snapshot = api.route('POST', 'snapshots', legacy_snapshot(original))
    manifest = {'label': LEGACY_LABEL, 'snapshot': snapshot['id'], 'rehearsals': {}}
    for name, waves in LEGACY_PLANS.items():
        record = api.route('POST', 'rehearsals',
                           {'snapshot': snapshot['id'], 'waves': waves})
        manifest['rehearsals'][name] = {'id': record['id'],
                                        'status': record['result']['status']}
    write_json(out / 'manifest.json', manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE.parent / 'upstream-state')
    args = parser.parse_args()
    build(args.out)


if __name__ == '__main__':
    main()
