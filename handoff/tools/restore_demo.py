"""Restore demo for the Perchcape handoff package.

Two halves, in the order a receiving shift would use them:

A. Offline replay from the attachments alone.  For every case marked
   ``offline_replay: true`` the demo rebuilds the input (shared base snapshot
   plus patch, when the case has one), runs it through the production rehearsal
   path in a fresh archive, and compares the rehearsal id and result digest with
   index.json.  It also prints, for each deliberate counterexample, the field
   that distinguishes it from the case it would otherwise be confused with.

B. Fetch-by-index for the summary-only case.  The demo first shows that the
   package cannot replay it (no snapshot file, plan kept only as a hint).  Then,
   given ``--upstream`` pointing at the prior-shift archive, it fetches the
   original snapshot and rehearsal by the ids recorded in index.json, replays
   them, and reports whether the stored result still matches.

Usage:
    python3 handoff/tools/restore_demo.py [--root handoff] [--upstream handoff/upstream-state]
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
    apply_patch, normalize_snapshot, read_json,
)
from rebuild_variant import rebuild  # noqa: E402

from perchcape.api import API  # noqa: E402
from perchcape.archive import Archive  # noqa: E402
from perchcape.canonical import fingerprint  # noqa: E402
from perchcape.store import Store  # noqa: E402

PAIRS = [
    ('B-two-4', 'B-two-3', 'status',
     '同快照、同目标；低谷 3 分钟时第二波阻断，4 分钟时通过。'),
    ('B-two-4', 'B-rev-4', 'itinerary',
     '同快照、同目标；倒序后 beacon-1 第 4 分钟回暖、beacon-0 第 8 分钟，'
     '末态就绪数相同但落位与回暖时刻不同。'),
    ('B-one-ink', 'Z-one-ink', 'zone',
     '同目标、同末态就绪数 2/4/1；鹤滩改判河西后 beacon-0 改落 gull-sand。'),
]


def describe(case_row):
    ready = case_row.get('final_ready') or {}
    counts = ' '.join(f'{name.split("/")[-1]}={value}' for name, value in ready.items())
    route = ''
    if case_row.get('itinerary'):
        route = ' '.join(f'{" ".join(m["pod"].split("/")[1:])}->{m["to_node"]}@{m["ready_at"]}'
                         for m in case_row['itinerary'])
    return (f"{case_row['case']:16s} {case_row['disposition']:24s} "
            f"{case_row['status']:9s} {counts}  {route}")


def half_a(root: Path, index: dict, transcript: list):
    print('A. 仅用附件离线重放')
    print('   配额:', json.dumps(index['quota'], ensure_ascii=False))
    base_file = index['shared_inputs']['base_snapshot']['file']
    base_payload = read_json(root / base_file)
    base_id = index['shared_inputs']['base_snapshot']['id']
    results = {}
    with TemporaryDirectory(prefix='perchcape-demo-') as state:
        api = API(Archive(Store(Path(state))))
        frozen = api.route('POST', 'snapshots', base_payload)
        print(f'   共享输入 {base_file} -> {frozen["id"]} '
              f'({"一致" if frozen["id"] == base_id else "不一致"})')
        if frozen['id'] != base_id:
            raise SystemExit('base snapshot mismatch')

        variant_payloads = {}
        for name, patch_entry in index['shared_inputs']['patches'].items():
            payload, patch = rebuild(root / patch_entry['file'])
            variant = api.route('POST', 'snapshots', payload)
            differences = api.route('POST', 'compare',
                                    {'left': base_id, 'right': variant['id']})['changes']
            changed = [f"{entry['key']}:{sorted(entry.get('fields', {}))}" for kind in differences
                       for entry in differences[kind]]
            print(f'   补丁 {name:24s} -> {variant["id"]} '
                  f'({"一致" if variant["id"] == patch_entry["variant_snapshot"] else "不一致"}) '
                  f'差异 {changed}')
            variant_payloads[name] = payload

        print()
        for row in index['cases']:
            if not row['offline_replay']:
                continue
            document = read_json(root / row['file'])
            reference = document['snapshot']['reference']
            payload = (base_payload if isinstance(reference, str)
                       else apply_patch(base_payload, read_json(root / reference['patch'])))
            snapshot_id = normalize_snapshot(payload).id
            replay = api.route('POST', 'rehearsals',
                               {'snapshot': snapshot_id,
                                'waves': document['plan']['waves'],
                                'pressure': document['plan']['pressure']})
            ok = (replay['id'] == row['rehearsal_id']
                  and fingerprint(replay['result']) == row['result_sha256'])
            results[row['case']] = replay['result']
            print(f'   {"OK  " if ok else "FAIL"} {describe(row)}')
            transcript.append({'case': row['case'], 'phase': 'offline-replay',
                               'rehearsal_id': replay['id'],
                               'result_sha256': fingerprint(replay['result']),
                               'matches_index': ok})
            if not ok:
                raise SystemExit(f'offline replay mismatch for {row["case"]}')

    print('\n   反例为何不能被“最终就绪数”冒充：')
    for left, right, field, why in PAIRS:
        print(f'   {left} vs {right} [{field}] {why}')
        transcript.append({'pair': [left, right], 'distinguishing_field': field, 'why': why})
    return results


def half_b(root: Path, index: dict, upstream: Path | None, transcript: list):
    print('\nB. 仅摘要的结论：先拒绝冒充，再按索引另取')
    row = next(case for case in index['cases'] if case['case'] == 'L-sand-1')
    document = read_json(root / row['file'])
    print('   包内文件:', json.dumps({key: document[key] for key in
                                     ('evidence_grade', 'offline_replay', 'warning')},
                                    ensure_ascii=False))
    print('   快照引用:', document['snapshot'])
    print('   索引给出的另取线索:',
          json.dumps({'snapshot': index['upstream']['legacy_snapshot'],
                      'rehearsal': index['upstream']['legacy_rehearsal']}, ensure_ascii=False))
    missing = []
    if document['snapshot']['reference'] is None:
        missing.append('原快照文件（reference 为空）')
    if document['plan'].get('note'):
        missing.append('原规范波次输入（仅存线索，不可复算）')
    if not document.get('result_sha256'):
        missing.append('最终结果摘要值')
    print('   包内不能复算，缺:', '、'.join(missing) or '无')
    transcript.append({'case': 'L-sand-1', 'phase': 'refuse-claim', 'missing': missing})

    if upstream is None:
        print('   未提供 --upstream；到此为止，L-sand-1 保持“未复算”。')
        return
    archive = Archive(Store(Path(upstream)))
    upstream_rehearsal = archive.get(index['upstream']['legacy_rehearsal'])
    upstream_snapshot = archive.input(upstream_rehearsal['inputs']['snapshot'])
    print(f'   取回快照 {upstream_snapshot.id}（标签 {upstream_snapshot.data["label"]}）')
    print('   取回档案输入:', json.dumps(upstream_rehearsal['inputs']['waves'], ensure_ascii=False))
    replay = archive.replay(index['upstream']['legacy_rehearsal'])
    matches = (replay['matches']
               and fingerprint(replay['result']) == document['result_sha256']
               and fingerprint(replay['result']) == row['result_sha256'])
    print(f'   {"OK  " if matches else "FAIL"} 复算与存档结果一致={replay["matches"]} '
          f'与包内摘要摘要值一致={fingerprint(replay["result"]) == document["result_sha256"]}')
    print('   结论升级为已复算，但依据在来源档案，不在附件包里。')
    transcript.append({'case': 'L-sand-1', 'phase': 'fetch-by-index',
                       'snapshot': upstream_snapshot.id,
                       'rehearsal_id': index['upstream']['legacy_rehearsal'],
                       'replay_matches': replay['matches'],
                       'matches_summary_digest': fingerprint(replay['result']) == row['result_sha256']})
    if not matches:
        raise SystemExit('upstream replay did not match the summary digest')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=HERE.parent)
    parser.add_argument('--upstream', type=Path)
    args = parser.parse_args()
    index = read_json(args.root / 'index.json')
    transcript = []
    half_a(args.root, index, transcript)
    half_b(args.root, index, args.upstream, transcript)
    out = args.root / 'demo' / 'restore-transcript.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(json.dumps(transcript, ensure_ascii=False, indent=1).encode('utf-8') + b'\n')
    print('\n演示记录写入', out.relative_to(args.root))


if __name__ == '__main__':
    main()
