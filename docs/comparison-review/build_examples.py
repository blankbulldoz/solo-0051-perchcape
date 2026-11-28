#!/usr/bin/env python3
"""Derive the comparison-review evidence snapshots from examples/estuary.json.

Every derived file is the frozen example plus the exact deltas listed in
manifest.json.  No other bytes are changed, so the snapshot ids (and every
difference verdict quoted in review.md) can be reproduced from this script.

    python3 -I docs/comparison-review/build_examples.py
"""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'examples' / 'estuary.json'
OUT = Path(__file__).resolve().parent / 'examples'


def node(snapshot, name):
    return next(item for item in snapshot['nodes'] if item['name'] == name)


def workload(snapshot, name):
    return next(item for item in snapshot['workloads'] if item['name'] == name)


def pod(snapshot, name):
    return next(item for item in snapshot['pods'] if item['name'] == name)


def budget(snapshot, name):
    return next(item for item in snapshot['budgets'] if item['name'] == name)


def derive(raw):
    base = copy.deepcopy(raw)

    rebuild = copy.deepcopy(raw)
    node(rebuild, 'gull-ink')['uid'] = 'node-gull-ink-2'
    pod(rebuild, 'beacon-0')['uid'] = 'pod-beacon-0-2'
    rebuild['label'] = '河口池 · r4 · gull-ink 复建'

    zone = copy.deepcopy(raw)
    node(zone, 'heron-shale')['capacity']['memory'] = 4608
    node(zone, 'tern-reed')['capacity']['memory'] = 3584
    zone['label'] = '河口池 · r4 · 容量对调'

    warmup = copy.deepcopy(raw)
    workload(warmup, 'sounder')['warmup'] = 3
    warmup['label'] = '河口池 · r4 · sounder 回暖 3'

    rule = copy.deepcopy(raw)
    budget(rule, 'beacon-min')['min_available'] = '67%'
    rule['label'] = '河口池 · r4 · beacon-min 67%'

    absolute = copy.deepcopy(raw)
    budget(absolute, 'beacon-min')['min_available'] = 2
    absolute['label'] = '河口池 · r4 · beacon-min 绝对 2'

    relabel = copy.deepcopy(raw)
    relabel['label'] = '河口池 · r4（仅改标记）'

    inert = copy.deepcopy(raw)
    node(inert, 'tern-flint')['capacity']['cpu'] = 2600
    inert['label'] = '河口池 · r4 · 闲置容量 +500'

    orphan = copy.deepcopy(raw)
    orphan['pods'] = [item for item in orphan['pods'] if item['owner'] != 'sounder']
    orphan['label'] = '河口池 · r4 · 无 sounder 实例'

    return {
        'base': (base, []),
        'A-rebuild': (rebuild, [
            'nodes[gull-ink].uid node-gull-ink-1 → node-gull-ink-2',
            'pods[estuary/beacon-0].uid pod-beacon-0-1 → pod-beacon-0-2',
            'label → 河口池 · r4 · gull-ink 复建',
        ]),
        'B-zone': (zone, [
            'nodes[heron-shale].capacity.memory 3584 → 4608',
            'nodes[tern-reed].capacity.memory 4608 → 3584',
            'label → 河口池 · r4 · 容量对调',
        ]),
        'C-warmup': (warmup, [
            'workloads[estuary/sounder].warmup 2 → 3',
            'label → 河口池 · r4 · sounder 回暖 3',
        ]),
        'D-rule': (rule, [
            'budgets[estuary/beacon-min].min_available 66% → 67%',
            'label → 河口池 · r4 · beacon-min 67%',
        ]),
        'E-relabel': (relabel, [
            'label → 河口池 · r4（仅改标记）',
        ]),
        'F-inert': (inert, [
            'nodes[tern-flint].capacity.cpu 2100 → 2600',
            'label → 河口池 · r4 · 闲置容量 +500',
        ]),
        'G-absolute': (absolute, [
            'budgets[estuary/beacon-min].min_available 66% → 2（绝对数）',
            'label → 河口池 · r4 · beacon-min 绝对 2',
        ]),
        'H-orphan': (orphan, [
            '删除 pods[estuary/sounder-0] 与 pods[estuary/sounder-1]（保留工作负载 sounder）',
            'label → 河口池 · r4 · 无 sounder 实例',
        ]),
    }


def main():
    raw = json.loads(SOURCE.read_text(encoding='utf-8'))
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {
        'source': 'examples/estuary.json',
        'note': ('每个派生快照只包含清单中的逐项改动；label 仅供辨认，'
                 '不参与调度计算，但会进入快照内容摘要。'),
        'snapshots': {},
    }
    for name, (snapshot, delta) in derive(raw).items():
        filename = f'{name}.json'
        (OUT / filename).write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n',
                                    encoding='utf-8')
        manifest['snapshots'][name] = {'file': filename, 'delta': delta}
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                       encoding='utf-8')
    print('wrote', ', '.join(sorted(p.name for p in OUT.iterdir())))


if __name__ == '__main__':
    main()
