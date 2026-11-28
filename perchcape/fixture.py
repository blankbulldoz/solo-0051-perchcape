"""构造迁移演练用的旧文件档案目录。

布局（全部通过生产 FileStore/Archive 路径生成，再人为制造两类旧账）：
- 快照 S1 被两个预演 R1、R2 共用；快照 S2 被 R3 引用——多档案共用快照。
- R4 是悬挂预演：引用的原始快照从未归档，证据本身仍可下载但不可复演。
- R5 先正常归档，再把文件截断成无法解析的 JSON——一处截断记录，属待修。
迁移的“重复迁入”由对同一目录执行两次 migrate 覆盖，不在夹具内制造。
"""
import hashlib
import json
import shutil
from copy import deepcopy
from pathlib import Path

from .archive import Archive
from .canonical import encode, fingerprint
from .example import sample
from .store import FileStore


def _second_snapshot():
    """基于示例改一个节点标签，得到另一份合法但身份不同的快照。"""
    data = deepcopy(sample())
    data['label'] = '河口池 · r4 · 迁移夹具变体'
    data['nodes'][0]['labels']['tier'] = 'migration-fixture'
    return data


def _dangling_payload():
    missing_snapshot = hashlib.sha256(b'perchcape-fixture-missing-snapshot').hexdigest()
    inputs = dict(snapshot=missing_snapshot,
                  waves=[dict(nodes=['gull-ink'], wait=0)],
                  pressure=dict(offline=[], reserves={}),
                  ruleset='perchcape-1')
    return dict(inputs=inputs, result={'status': 'fixture-placeholder'}), missing_snapshot


def build_legacy_fixture(output):
    output = Path(output)
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    store = FileStore(output)
    archive = Archive(store)

    s1 = archive.freeze(sample())
    s2 = archive.freeze(_second_snapshot())
    r1 = archive.record(s1['id'], {'waves': [dict(nodes=['gull-ink'], wait=0)]}, {})
    r2 = archive.record(
        s1['id'], {'waves': [dict(nodes=['gull-ink'], wait=0),
                             dict(nodes=['gull-sand'], wait=4)]}, {})
    r3 = archive.record(s2['id'], {'waves': [dict(nodes=['gull-sand'], wait=0)]}, {})

    dangling, missing_snapshot = _dangling_payload()
    dangling_id = fingerprint(dangling)
    store.put('rehearsals', dangling_id, dangling)
    # 注意：刻意不归档 missing_snapshot，制造没有原始快照的档案。

    r5 = archive.record(s1['id'], {'waves': [dict(nodes=['heron-shale'], wait=0)]},
                        {'offline': ['heron-shale']})
    truncated_path = store.path('rehearsals', r5['id'])
    raw = truncated_path.read_bytes()
    # 截断到约三分之一并破坏闭合，确保 JSON 无法解析。
    truncated_path.write_bytes(raw[: max(32, len(raw) // 3)])

    return {
        'fixture_dir': str(output),
        'snapshots': {'s1': s1['id'], 's2': s2['id']},
        'rehearsals': {
            'r1_shared_s1': r1['id'],
            'r2_shared_s1': r2['id'],
            'r3_uses_s2': r3['id'],
            'r4_dangling_missing_snapshot': dangling_id,
            'r5_truncated_unparseable': r5['id'],
        },
        'shared_snapshot': s1['id'],
        'missing_snapshot': missing_snapshot,
        'truncated_file': str(truncated_path.relative_to(output)),
        'files_on_disk': sorted(str(p.relative_to(output))
                                for p in output.rglob('*.json')),
        'canonical_bytes': {
            'r1': len(encode(r1)), 'r4_dangling': len(encode(dangling)),
        },
    }
