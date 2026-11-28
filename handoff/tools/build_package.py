"""Build the Perchcape shift-handoff attachment package.

Everything under ``attachments/`` is produced through the application's existing
operations (POST snapshots / POST rehearsals / POST compare), or through the
deterministic variant reconstruction described by a patch file.  No cluster is
contacted and no new Perchcape behaviour is added.

Usage:
    python3 handoff/tools/build_package.py [--out handoff]

The build is deterministic: running it twice produces byte-identical files and
identical snapshot / rehearsal identifiers.  The build fails if the attachments
would exceed the delivery quota.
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
    ROOT, apply_patch, condense, encoded, read_json, write_json,
)
from legacy_fixture import LEGACY_LABEL, LEGACY_PLAN, legacy_snapshot  # noqa: E402

from perchcape.api import API  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.canonical import fingerprint  # noqa: E402
from perchcape.store import Store  # noqa: E402

BASE_LABEL = '河口池 · r4'
BASE_FILE = 'attachments/snapshot/base-estuary-r4.snapshot.json'

# Attachment quota for this delivery, in bytes.  Only files under attachments/
# count.  index.json, HANDOFF.md and tools/ are delivered but not attachments.
QUOTA_BYTES = 16_384

# One full snapshot is shipped.  Every other snapshot is a named, reversible
# patch against it, so the zone / warmup difference stays traceable to its origin.
PATCHES = [
    dict(
        name='zone-heron-shale-west',
        target_label='河口池 · r4 · 鹤滩河西',
        meaning='鹤滩由河东改判为河西；soundings 卷只允许河东，区一变候选随之改变。',
        edits=[dict(collection='nodes', key='heron-shale', field='zone',
                   before='河东', after='河西')],
    ),
    dict(
        name='warmup-beacon-2',
        target_label='河口池 · r4 · 回暖2',
        meaning='beacon 替身回暖由 4 分钟缩短为 2 分钟。',
        edits=[dict(collection='workloads', key='estuary/beacon', field='warmup',
                   before=4, after=2)],
    ),
]

# Cases, listed here in the disposition order used by HANDOFF.md.
# ``snapshot`` is ('base',) or ('patch', <patch name>).  ``basis`` and
# ``differentiators`` live in index.json / HANDOFF.md, not in the attachment.
CASES = [
    dict(
        id='B-two-4',
        disposition='prescribe',
        snapshot=('base',),
        waves=[dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=4)],
        basis='两波在基准快照与 4 分钟低谷下完成；第二波开始时 beacon 替身已回暖。',
        differentiators=['trough:4'],
    ),
    dict(
        id='B-one-ink',
        disposition='prescribe',
        snapshot=('base',),
        waves=[dict(nodes=['gull-ink'], wait=0)],
        basis='单节点目标；完成后 beacon-min 与 core-floor 均留在保底之上。',
        differentiators=['trough:0'],
    ),
    dict(
        id='Z-one-ink',
        disposition='prescribe-with-condition',
        snapshot=('patch', 'zone-heron-shale-west'),
        waves=[dict(nodes=['gull-ink'], wait=0)],
        basis=('区改判后 heron-shale 不再可接 soundings 卷，beacon-0 改落 gull-sand。'
               '最终就绪数与 B-one-ink 同为 2/4/1，只看末态无法分辨。'),
        differentiators=['zone:heron-shale-west'],
    ),
    dict(
        id='W-two-3',
        disposition='prescribe-with-condition',
        snapshot=('patch', 'warmup-beacon-2'),
        waves=[dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=3)],
        basis=('与 B-two-3 同为 3 分钟低谷；若 beacon 回暖确为 2 分钟，第二波可通过。'
               '末态就绪数仍为 2/5/2，与 B-two-4 相同。'),
        differentiators=['warmup:2', 'trough:3'],
    ),
    dict(
        id='B-two-3',
        disposition='recheck',
        snapshot=('base',),
        waves=[dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=3)],
        basis=('第二波低谷 3 分钟短于 beacon 的 4 分钟回暖，beacon-min 本波只剩 2 就绪，'
               '第二波阻断。末态就绪数与 B-two-4 相同，不能据末态照排。'),
        differentiators=['trough:3', 'counterexample'],
    ),
    dict(
        id='B-rev-4',
        disposition='recheck',
        snapshot=('base',),
        waves=[dict(nodes=['gull-sand'], wait=0), dict(nodes=['gull-ink'], wait=4)],
        basis=('快照与两波目标同 B-two-4，仅顺序倒置。末态就绪数为 2/4/1，'
               'beacon-1 第 4 分钟回暖，beacon-0 要等到第 8 分钟。'),
        differentiators=['order:reversed'],
    ),
    dict(
        id='Z-two-4',
        disposition='recheck',
        snapshot=('patch', 'zone-heron-shale-west'),
        waves=[dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=4)],
        basis=('方案与 B-two-4 相同，但鹤滩改判河西后第一波 beacon-0 落 gull-sand，'
               '第二波因 beacon-min 阻断。'),
        differentiators=['zone:heron-shale-west', 'counterexample'],
    ),
]

LEGACY = dict(
    id='L-sand-1',
    disposition='unverified',
    waves=LEGACY_PLAN,
    basis=(f'上一班次留存摘要（{LEGACY_LABEL}）。原快照与波次规范输入都未随包交付，'
           '本包不声明复算，结论只作线索。'),
    differentiators=['legacy:input-not-shipped'],
)


def lean_case(case):
    return {key: case[key] for key in ('id', 'disposition', 'waves', 'basis')}


def build(out_root: Path):
    original = read_json(ROOT / 'examples' / 'estuary.json')
    out_root = Path(out_root)
    for folder in ('snapshot', 'patches', 'cases'):
        (out_root / 'attachments' / folder).mkdir(parents=True, exist_ok=True)

    files = []
    cases_out = []
    with TemporaryDirectory(prefix='perchcape-handoff-') as state:
        api = API(Archive(Store(Path(state))))

        base = api.route('POST', 'snapshots', original)
        base_id, base_label = base['id'], base['label']
        if base_label != BASE_LABEL:
            raise RuntimeError(f'base label drifted from {BASE_LABEL!r}: {base_label!r}')
        base_payload = {key: value for key, value in base.items() if key != 'id'}
        size, digest = write_json(out_root / BASE_FILE, base_payload)
        if digest != base_id:
            raise RuntimeError('base snapshot file does not hash to its id')
        files.append(dict(path=BASE_FILE, bytes=size, sha256=digest, role='shared-input'))

        patch_info = {}
        for spec in PATCHES:
            variant_payload = apply_patch(base_payload, dict(spec, base_label=base_label))
            frozen = api.route('POST', 'snapshots', variant_payload)
            differences = api.route('POST', 'compare',
                                    {'left': base_id, 'right': frozen['id']})['changes']
            document = {
                'kind': 'snapshot-patch',
                'name': spec['name'],
                'base_snapshot': base_id,
                'base_label': base_label,
                'base_file': BASE_FILE,
                'target_label': spec['target_label'],
                'variant_snapshot': frozen['id'],
                'meaning': spec['meaning'],
                'edits': spec['edits'],
                'rebuild': ('python3 handoff/tools/rebuild_variant.py '
                            f'--patch attachments/patches/{spec["name"]}.json'),
            }
            relative = f'attachments/patches/{spec["name"]}.json'
            size, digest = write_json(out_root / relative, document)
            files.append(dict(path=relative, bytes=size, sha256=digest, role='patch'))
            patch_info[spec['name']] = dict(document=document, id=frozen['id'],
                                            reference=relative, differences=differences)

        for case in CASES:
            if case['snapshot'][0] == 'base':
                snapshot_id, snapshot_ref = base_id, BASE_FILE
            else:
                patch = patch_info[case['snapshot'][1]]
                snapshot_id = patch['id']
                snapshot_ref = {'base': BASE_FILE, 'patch': patch['reference'],
                                'reconstructed_id': patch['id']}
            record = api.route('POST', 'rehearsals',
                               {'snapshot': snapshot_id, 'waves': case['waves'],
                                'pressure': {}})
            document = {
                'kind': 'rehearsal-case',
                'case': case['id'],
                'disposition': case['disposition'],
                'evidence_grade': 'recomputed-offline',
                'offline_replay': True,
                'snapshot': {'id': snapshot_id, 'reference': snapshot_ref},
                'plan': {'waves': case['waves'], 'pressure': {}},
                'rehearsal_id': record['id'],
                'result_sha256': fingerprint(record['result']),
                'summary': condense(record['result']),
            }
            relative = f'attachments/cases/{case["id"]}.json'
            size, digest = write_json(out_root / relative, document)
            files.append(dict(path=relative, bytes=size, sha256=digest, role='case'))
            cases_out.append(dict(case=case, document=document, path=relative,
                                  bytes=size, sha256=digest, result=record['result']))

        legacy_snapshot_object = api.route('POST', 'snapshots', legacy_snapshot(original))
        legacy_snapshot_id = legacy_snapshot_object['id']
        legacy_record = api.route('POST', 'rehearsals',
                                  {'snapshot': legacy_snapshot_id, 'waves': LEGACY['waves'],
                                   'pressure': {}})
        legacy_document = {
            'kind': 'rehearsal-summary',
            'case': LEGACY['id'],
            'disposition': LEGACY['disposition'],
            'evidence_grade': 'summary-only',
            'offline_replay': False,
            'warning': '摘要结论，未复算；不得作为可照排依据。先按索引向来源档案取原件。',
            'snapshot': {'id': legacy_snapshot_id, 'reference': None},
            'plan': {'waves': LEGACY['waves'], 'pressure': {},
                     'note': '仅存线索；原规范波次输入未随包交付，不能据此复算。'},
            'upstream_rehearsal': legacy_record['id'],
            'result_sha256': fingerprint(legacy_record['result']),
            'summary': {
                'status': legacy_record['result']['status'],
                'end_minute': legacy_record['result']['end_minute'],
                'availability': [{key: row[key] for key in
                                  ('budget', 'desired', 'minimum', 'ready', 'after', 'allowed')}
                                 for row in legacy_record['result']['availability']],
                'retained_note': '原档案的逐波预算与搬移明细未抄入本包。',
            },
        }
        relative = f'attachments/cases/{LEGACY["id"]}.json'
        size, digest = write_json(out_root / relative, legacy_document)
        files.append(dict(path=relative, bytes=size, sha256=digest, role='case'))
        legacy_out = dict(document=legacy_document, path=relative, bytes=size,
                          sha256=digest, result=legacy_record['result'])

        # Baseline for the notes: what shipping one full bundle per case would
        # have cost.  Not delivered; only the number is reported.
        naive = 0
        for item in cases_out:
            bundle = api.route('GET', f"rehearsals/{item['document']['rehearsal_id']}/bundle")
            naive += len(encoded(bundle))

    used = sum(item['bytes'] for item in files)
    if used > QUOTA_BYTES:
        raise RuntimeError(f'attachments exceed quota: {used} > {QUOTA_BYTES}')

    rows = []
    for item in cases_out:
        rows.append({
            'case': item['case']['id'],
            'disposition': item['case']['disposition'],
            'evidence_grade': 'recomputed-offline',
            'offline_replay': True,
            'basis': item['case']['basis'],
            'differentiators': item['case']['differentiators'],
            'file': item['path'],
            'bytes': item['bytes'],
            'sha256': item['sha256'],
            'snapshot_id': item['document']['snapshot']['id'],
            'snapshot_reference': item['document']['snapshot']['reference'],
            'rehearsal_id': item['document']['rehearsal_id'],
            'result_sha256': item['document']['result_sha256'],
            'status': item['result']['status'],
            'end_minute': item['result']['end_minute'],
            'final_ready': {row['budget']: row['ready']
                            for row in item['result']['availability']},
            'itinerary': [
                {'pod': move['pod'], 'to_node': move['to_node'],
                 'ready_at': move['ready_at']}
                for wave in item['result']['waves'] for move in wave.get('moves', [])],
        })
    rows.append({
        'case': LEGACY['id'],
        'disposition': LEGACY['disposition'],
        'evidence_grade': 'summary-only',
        'offline_replay': False,
        'basis': LEGACY['basis'],
        'differentiators': LEGACY['differentiators'],
        'file': legacy_out['path'],
        'bytes': legacy_out['bytes'],
        'sha256': legacy_out['sha256'],
        'snapshot_id': legacy_document['snapshot']['id'],
        'snapshot_reference': None,
        'rehearsal_id': None,
        'upstream_rehearsal': legacy_document['upstream_rehearsal'],
        'result_sha256': legacy_document['result_sha256'],
        'status': legacy_out['result']['status'],
        'end_minute': legacy_out['result']['end_minute'],
        'final_ready': {row['budget']: row['ready']
                        for row in legacy_out['result']['availability']},
        'itinerary': None,
    })

    index = {
        'package': 'perchcape-handoff',
        'ruleset': cases_out[0]['result']['ruleset'],
        'quota': {'attachments_bytes': QUOTA_BYTES, 'used_bytes': used,
                  'remaining_bytes': QUOTA_BYTES - used},
        'shared_inputs': {
            'base_snapshot': {'id': base_id, 'file': BASE_FILE,
                              'note': '唯一整份快照；两个变体都以补丁引用它。'},
            'patches': {name: {'file': info['reference'], 'variant_snapshot': info['id'],
                               'base_snapshot': base_id,
                               'differences': info['differences']}
                        for name, info in patch_info.items()},
        },
        'cases': rows,
        'files': files,
        'upstream': {
            'note': '仅用于复原演示，不属于 attachments/。',
            'legacy_snapshot': legacy_document['snapshot']['id'],
            'legacy_rehearsal': legacy_document['upstream_rehearsal'],
        },
    }
    write_json(out_root / 'index.json', index)

    print(json.dumps({
        'base_snapshot': base_id,
        'patches': {name: info['id'] for name, info in patch_info.items()},
        'legacy': {'snapshot': legacy_document['snapshot']['id'],
                   'rehearsal': legacy_document['upstream_rehearsal']},
        'attachments_used': used, 'quota': QUOTA_BYTES,
        'remaining': QUOTA_BYTES - used,
        'naive_seven_full_bundles': naive,
    }, ensure_ascii=False, indent=1))
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE.parent)
    args = parser.parse_args()
    build(args.out)


if __name__ == '__main__':
    main()
