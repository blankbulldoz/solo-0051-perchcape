"""Shared helpers for building and replaying the Perchcape handoff package.

Only the public Perchcape operations (POST snapshots / rehearsals / compare,
GET replay) and the pure functions they call are used.  Nothing here talks to a
cluster.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perchcape import rehearsal, scenario, snapshot  # noqa: E402
from perchcape.canonical import encode  # noqa: E402


def read_json(path):
    return json.loads(Path(path).read_bytes())


def encoded(value):
    return encode(value)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    """Write canonical compact JSON; return (bytes, sha256)."""
    data = encode(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return len(data), sha256_bytes(data)


def item_key(collection, item):
    return item['name'] if collection == 'nodes' else f"{item['namespace']}/{item['name']}"


def get_path(value, path):
    for part in path:
        value = value[part]
    return value


def set_path(value, path, replacement):
    target = value
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = replacement


def apply_patch(base_payload, patch):
    """Rebuild a variant snapshot from the shipped base snapshot plus a patch.

    Each edit carries a ``before`` expectation, so a patch applied to the wrong
    base fails loudly instead of producing a silently different snapshot.
    """
    payload = copy.deepcopy(base_payload)
    if 'id' in payload:
        raise ValueError('base snapshot payload must not carry a synthetic id field')
    if payload.get('label') != patch['base_label']:
        raise ValueError(f"base label mismatch: {payload.get('label')} != {patch['base_label']}")
    payload['label'] = patch['target_label']
    for edit in patch['edits']:
        collection, key = edit['collection'], edit['key']
        path = [edit['field']] if isinstance(edit['field'], str) else list(edit['field'])
        matches = [entry for entry in payload[collection]
                   if item_key(collection, entry) == key]
        if len(matches) != 1:
            raise ValueError(f"patch key {collection}/{key} matched {len(matches)} objects")
        current = get_path(matches[0], path)
        if current != edit['before']:
            raise ValueError(f"patch precondition failed at {collection}/{key}/{path}: "
                             f"{current!r} != {edit['before']!r}")
        set_path(matches[0], path, edit['after'])
    return payload


def normalize_snapshot(payload):
    """Normalize exactly as POST /snapshots does; snapshot.read verifies references."""
    return snapshot.read(payload)


def normalize_case(snapshot_object, case):
    waves = scenario.read({'waves': case['waves']}, snapshot_object)
    pressure = scenario.pressure(case.get('pressure') or {}, snapshot_object)
    return waves, pressure


def condense(result):
    """Project a full rehearsal result onto the fields carried by a case attachment.

    Only the facts needed to triage a case are kept: per-wave status and
    blocker, per-move pod/target/ready minute, the end-state ready counts and
    pending recoveries.  Everything else is one offline replay away because the
    case ships the snapshot (or its patch) and the plan.
    """
    waves = []
    for wave in result['waves']:
        row = {'index': wave['index'], 'minute': wave['minute'], 'status': wave['status']}
        if wave.get('blocker'):
            row['blocker'] = wave['blocker']
        moves = [{'pod': move['pod'], 'from_node': move['from_node'],
                  'to_node': move['to_node'], 'ready_at': move['ready_at']}
                 for move in wave.get('moves', [])]
        if moves:
            row['moves'] = moves
        waves.append(row)
    availability = []
    for row in result['availability']:
        availability.append({key: row[key] for key in
                             ('budget', 'desired', 'minimum', 'ready', 'after', 'allowed')})
    return {
        'status': result['status'],
        'end_minute': result['end_minute'],
        'waves': waves,
        'availability': availability,
        'pending': result['pending'],
        'drained': result['drained'],
    }


def itinerary(result):
    """Pod -> final node/gen/ready rows; distinguishes equal ready counts."""
    rows = []
    for wave in result['waves']:
        for move in wave.get('moves', []):
            rows.append({'pod': move['pod'], 'to_node': move['to_node'],
                         'ready_at': move['ready_at']})
    return rows
