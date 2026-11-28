"""Verify the handoff package without trusting any prose in it.

Checks, in order:
  1. Every attachment's bytes and sha256 match index.json.
  2. The shipped base snapshot re-freezes to the recorded id.
  3. Each patch rebuilds its variant snapshot to the recorded id.
  4. Each recomputed-offline case replays to its recorded result digest.
  5. The summary-only case refuses to claim replay and matches its warning.
  6. Attachment bytes stay within the declared quota.

Usage:
    python3 handoff/tools/verify_package.py [--root handoff]

Exit status is non-zero if any check fails.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from handoff_common import (  # noqa: E402
    apply_patch, normalize_snapshot, read_json, sha256_bytes,
)
from rebuild_variant import rebuild  # noqa: E402

from perchcape.api import API  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.canonical import fingerprint  # noqa: E402
from perchcape.store import Store  # noqa: E402


def check(root: Path):
    index = read_json(root / 'index.json')
    report = {'checks': [], 'failures': []}

    def record(name, ok, detail=None):
        report['checks'].append({'check': name, 'ok': bool(ok), 'detail': detail})
        if not ok:
            report['failures'].append({'check': name, 'detail': detail})

    used = 0
    for entry in index['files']:
        path = root / entry['path']
        data = path.read_bytes()
        used += len(data)
        record(f'file:{entry["path"]}',
               len(data) == entry['bytes'] and sha256_bytes(data) == entry['sha256'],
               {'bytes': len(data), 'sha256': sha256_bytes(data)})
    record('quota', used <= index['quota']['attachments_bytes'],
           {'used': used, 'quota': index['quota']['attachments_bytes']})

    base_entry = index['shared_inputs']['base_snapshot']
    base_payload = read_json(root / base_entry['file'])
    base_id = base_entry['id']
    record('base-snapshot-id', normalize_snapshot(base_payload).id == base_id, base_id)

    with TemporaryDirectory(prefix='perchcape-verify-') as state:
        api = API(Archive(Store(Path(state))))
        frozen = api.route('POST', 'snapshots', base_payload)
        record('base-freeze', frozen['id'] == base_id, frozen['id'])

        for name, patch_entry in index['shared_inputs']['patches'].items():
            payload, patch = rebuild(root / patch_entry['file'])
            variant = api.route('POST', 'snapshots', payload)
            record(f'patch:{name}',
                   variant['id'] == patch_entry['variant_snapshot'] == patch['variant_snapshot'],
                   variant['id'])
            differences = api.route('POST', 'compare',
                                    {'left': base_id, 'right': variant['id']})['changes']
            record(f'patch-diff:{name}', differences == patch_entry['differences'],
                   differences)

            # Verify each recorded edit still lands where the patch says it does.
            for edit in patch['edits']:
                if not isinstance(edit['field'], str):
                    continue
                target = next(entry for entry in payload[edit['collection']]
                              if (entry['name'] == edit['key']
                                  if edit['collection'] == 'nodes'
                                  else f"{entry['namespace']}/{entry['name']}" == edit['key']))
                record(f'patch-edit:{name}:{edit["key"]}.{edit["field"]}',
                       target[edit['field']] == edit['after'],
                       {'after': target[edit['field']], 'expected': edit['after']})

        for row in index['cases']:
            if not row['offline_replay']:
                record(f'case:{row["case"]}:summary-only',
                       row['evidence_grade'] == 'summary-only', row['evidence_grade'])
                continue
            document = read_json(root / row['file'])
            reference = document['snapshot']['reference']
            if isinstance(reference, str):
                payload = base_payload
            else:
                payload = apply_patch(base_payload, read_json(root / reference['patch']))
            replay = api.route('POST', 'rehearsals',
                               {'snapshot': normalize_snapshot(payload).id,
                                'waves': document['plan']['waves'],
                                'pressure': document['plan']['pressure']})
            matches = (replay['id'] == row['rehearsal_id']
                       and fingerprint(replay['result']) == row['result_sha256']
                       and replay['id'] == document['rehearsal_id'])
            record(f'case:{row["case"]}:replay', matches,
                   {'rehearsal_id': replay['id'], 'result_sha256': fingerprint(replay['result']),
                    'recorded': row['result_sha256']})

    record('summary-only-not-recomputed',
           all(not row['offline_replay'] for row in index['cases']
               if row['evidence_grade'] == 'summary-only'),
           'summary-only cases must never be marked replayable')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=HERE.parent)
    args = parser.parse_args()
    report = check(args.root)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    raise SystemExit(1 if report['failures'] else 0)


if __name__ == '__main__':
    main()
