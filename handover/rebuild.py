"""Rebuild every handover evidence bundle from the frozen source snapshot.

Runs the production archive code (no test doubles), checks each bundle against
the field values quoted in HANDOVER.md, and writes one canonical JSON file per
case plus a SHA-256 manifest.  Re-running must produce byte-identical files.

    python3 -I handover/rebuild.py

Use ``--check`` to rebuild into a temporary directory and compare against the
committed evidence without writing anything.
"""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import evidence_lib as lib
from perchcape.archive import Archive
from perchcape.canonical import encode, fingerprint
from perchcape.store import Store


def snapshots():
    return {'source': lib.source_snapshot(), 'observed': lib.observation_fixture()}


def build(directory):
    """Record every case through Archive and return {name: (bundle, summary)}."""
    archive = Archive(Store(directory))
    sources = snapshots()
    sealed = {}
    for case in lib.CASES:
        raw = sources[case['snapshot']]
        key = archive.freeze(raw)['id']
        record = archive.record(key, {'waves': case['waves'], 'pressure': case['pressure']},
                                case['pressure'])
        bundle = archive.bundle(record['id'])
        summary = lib.summarize(record['result'])
        lib.check(case['expect'], summary, case['name'])
        sealed[case['name']] = bundle
    return sealed


def manifest(sealed):
    return {name: {'evidence': bundle['evidence']['id'],
                   'snapshot': bundle['evidence']['inputs']['snapshot'],
                   'ruleset': bundle['evidence']['inputs']['ruleset'],
                   'sha256': fingerprint(bundle),
                   'bytes': len(encode(bundle))}
            for name, bundle in sorted(sealed.items())}


def write(sealed, output, extra=None):
    output.mkdir(parents=True, exist_ok=True)
    for name, bundle in sorted(sealed.items()):
        (output / f'{name}.json').write_bytes(encode(bundle))
    document = dict(manifest(sealed), **(extra or {}))
    (output / 'manifest.json').write_bytes(encode(document))
    return document


def compare(sealed, output):
    problems = []
    for name, bundle in sorted(sealed.items()):
        path = output / f'{name}.json'
        if not path.exists():
            problems.append(f'缺少 {path.name}')
        elif path.read_bytes() != encode(bundle):
            problems.append(f'{path.name} 与重建结果不同')
    expected = manifest(sealed)
    path = output / 'manifest.json'
    if path.exists():
        existing = json.loads(path.read_bytes())
        for name, row in expected.items():
            if existing.get(name) != row:
                problems.append(f'manifest.json 中 {name} 不一致')
    else:
        problems.append('缺少 manifest.json')
    return problems


def main():
    check = '--check' in sys.argv[1:]
    if check:
        with TemporaryDirectory(prefix='perchcape-handover-') as directory:
            sealed = build(directory)
        problems = compare(sealed, lib.EVIDENCE)
        if problems:
            print('证据与重建结果不一致：', *problems, sep='\n  ')
            return 1
        print(f'证据可重建：{len(sealed)} 份，内容逐字节一致。')
        return 0

    with TemporaryDirectory(prefix='perchcape-handover-') as directory:
        sealed = build(directory)
    source_raw = json.loads(lib.SOURCE.read_bytes())
    document = write(sealed, lib.EVIDENCE,
                     extra={'source': {'file': 'examples/estuary.json',
                                       'raw_sha256': fingerprint(source_raw),
                                       'snapshot_id': sealed['archive-A']['evidence']['inputs']['snapshot'],
                                       'fixture_snapshot_id':
                                           sealed['observation-after-B-gull-sand-now']['evidence']['inputs']['snapshot']}})
    print(json.dumps(document, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
