"""Rebuild a variant snapshot from the shipped base snapshot plus one patch.

Usage:
    python3 handoff/tools/rebuild_variant.py --patch attachments/patches/zone-heron-shale-west.json \
        --out /tmp/variant.json
    python3 handoff/tools/rebuild_variant.py --patch attachments/patches/zone-heron-shale-west.json --check

``--check`` only verifies that the rebuilt snapshot normalizes to the
``variant_snapshot`` id recorded in the patch and in index.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from handoff_common import apply_patch, normalize_snapshot, read_json, write_json  # noqa: E402


def rebuild(patch_path):
    patch = read_json(patch_path)
    base = read_json(Path(HERE).parent / patch['base_file'])
    payload = apply_patch(base, patch)
    return payload, patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--patch', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload, patch = rebuild(args.patch)
    actual = normalize_snapshot(payload).id
    if actual != patch['variant_snapshot']:
        raise SystemExit(f'FAIL {patch["name"]}: rebuilt {actual} != recorded {patch["variant_snapshot"]}')
    if args.out:
        write_json(args.out, payload)
    print(json.dumps({'patch': patch['name'], 'rebuilt_snapshot': actual,
                      'matches_record': True}, ensure_ascii=False))


if __name__ == '__main__':
    main()
