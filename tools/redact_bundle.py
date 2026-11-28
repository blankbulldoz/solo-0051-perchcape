#!/usr/bin/env python3
"""栖岬脱敏资料包的离线命令行工具。

导出（在持有原始档案的维护机上运行）：

    python3 tools/redact_bundle.py export --state-dir .perchcape-state \
        --rehearsal <64 位档案摘要> --profile minimum --out redactions/

验证（外部支持团队拿到资料包后，无集群身份、无原档案也可运行）：

    python3 tools/redact_bundle.py verify redactions/perchcape-redaction-minimum-*.json
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from perchcape.archive import Archive
from perchcape.canonical import encode
from perchcape.errors import InputError
from perchcape.redaction import PROFILES, build_bundle, verify_bundle
from perchcape.store import Store


def export_bundle(args):
    archive = Archive(Store(args.state_dir))
    bundle = build_bundle(archive, args.rehearsal, args.profile)
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / (f'perchcape-redaction-{args.profile}-'
                         f'{bundle["fingerprints"]["redacted_snapshot"][:12]}.json')
    target.write_bytes(encode(bundle))
    report = verify_bundle(json.loads(target.read_bytes()))
    print(json.dumps(dict(written=str(target), profile=args.profile,
                          verification=report), ensure_ascii=False, indent=2))
    return 0 if report['ok'] else 1


def verify_file(args):
    bundle = json.loads(Path(args.bundle).read_bytes())
    report = verify_bundle(bundle)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['ok'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='栖岬离线脱敏资料包工具')
    sub = parser.add_subparsers(dest='command', required=True)

    exporter = sub.add_parser('export', help='从本地档案导出脱敏资料包并即时验证')
    exporter.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'))
    exporter.add_argument('--rehearsal', required=True, help='预演档案的 64 位摘要')
    exporter.add_argument('--profile', required=True, choices=PROFILES)
    exporter.add_argument('--out', type=Path, default=Path('redactions'))
    exporter.set_defaults(func=export_bundle)

    verifier = sub.add_parser('verify', help='离线验证资料包是否仍足以证明原结论')
    verifier.add_argument('bundle', help='脱敏资料包 JSON 路径')
    verifier.set_defaults(func=verify_file)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (InputError, FileNotFoundError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
