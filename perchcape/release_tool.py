"""Deployment tool for the read-only handover instance.

Commands operate on a release root (``ROOT``) and never need a running server:

``package``   freeze selected evidence from a writable instance's state dir
              into ``ROOT/packages/<id>``
``activate``  verify a package in full and atomically point ``ROOT/current``
``publish``   package + activate in one step (the normal release operation)
``rollback``  verify a previous activated release and point ``current`` at it
``status``    show ``current``, every release with its verification verdict,
              and the activation log

A publish is successful only when every one of these holds:

1. the generated package passes full verification (manifest digest, exact file
   set, per-file byte digest, snapshot closure, replay);
2. it is present under ``ROOT/releases/<id>``;
3. ``ROOT/current`` resolves to that id;
4. a fresh verification of the installed release passes.

A package with missing files, altered bytes, an absent original snapshot or a
divergent replay is refused before the pointer moves; the previous release
keeps serving unchanged.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import release
from .canonical import encode
from .errors import InputError, IntegrityError, MissingError
from .store import Store

PACKAGES = 'packages'


def _evidence_payloads(state, rehearsals=None, snapshots=None):
    store = Store(Path(state))
    selected = store.keys('rehearsals') if rehearsals is None else sorted(set(rehearsals))
    records = {}
    for key in selected:
        payload = store.get('rehearsals', key)
        if release.digest(encode(payload)) != key:
            raise IntegrityError(f'档案 {key} 与状态目录内容不符')
        records[key] = payload
    needed = set() if snapshots is None else set(snapshots)
    for payload in records.values():
        needed.add(payload['inputs']['snapshot'])
    frozen = {}
    for key in sorted(needed):
        payload = store.get('snapshots', key)
        if release.digest(encode(payload)) != key:
            raise IntegrityError(f'快照 {key} 与状态目录内容不符')
        frozen[key] = payload
    return frozen, records


def package(root, state, rehearsals=None, snapshots=None):
    root = Path(root)
    frozen, records = _evidence_payloads(state, rehearsals, snapshots)
    if not records:
        raise InputError('没有可发布的预演档案')
    packages = root / PACKAGES
    packages.mkdir(parents=True, exist_ok=True)
    staging = packages / f'.build-{os.getpid()}'
    if staging.exists():
        shutil.rmtree(staging)
    try:
        identity = release.build_package(staging, frozen, records)
        target = packages / identity
        if target.exists():
            shutil.rmtree(staging)
            verify_report = release.verify(target, identity, release.RELEASE)
        else:
            staging.rename(target)
            verify_report = release.verify(target, identity, release.RELEASE)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {'package': str(target), 'id': identity, 'snapshots': sorted(frozen),
            'rehearsals': sorted(records), 'checks': verify_report['checks']}


def activate(root, package_dir, expected=None):
    result = release.activate(root, package_dir, expected)
    status = release.status(root)
    return result | {'status': status}


def publish(root, state, rehearsals=None, snapshots=None):
    built = package(root, state, rehearsals, snapshots)
    result = release.activate(root, built['package'], built['id'])
    status = release.status(root)
    active_ok = status['current'] == built['id']
    current_row = next((row for row in status['releases'] if row['release'] == built['id']), None)
    published = bool(active_ok and result['serving'] and current_row and current_row['valid']
                     and result['checks']['replay'])
    if not published:
        raise IntegrityError('发布后 current 未指向已校验的新版本')
    return {'published': True, 'release': built['id'], 'package': built['package'],
            'previous': result['previous'], 'checks': result['checks'],
            'serving': result['serving'], 'manifest': result['manifest'],
            'activation': result['activation'], 'status': status}


def adopt(root, bundle_path, base=None, activate=True):
    """Add one exported bundle to a new release, adopting it as a batch.

    The base is the release currently pointed at by ``current`` unless given.
    The new release contains every record already published plus the adopted
    one; nothing is ever replaced in place.
    """
    root = Path(root)
    bundle = json.loads(Path(bundle_path).read_bytes())
    base = release.current(root) if base is None else base
    directory = root / 'releases' / base
    report = release.verify(directory, base, release.RELEASE)
    snapshots, records = release.payloads(directory, report['manifest'])
    merged_snapshots, merged_records = release.adopt_payload(bundle, snapshots, records)
    packages = root / PACKAGES
    packages.mkdir(parents=True, exist_ok=True)
    staging = packages / f'.adopt-{os.getpid()}'
    if staging.exists():
        shutil.rmtree(staging)
    try:
        identity = release.build_package(staging, merged_snapshots, merged_records)
        target = packages / identity
        if target.exists():
            shutil.rmtree(staging)
        else:
            staging.rename(target)
        checks = release.verify(target, identity, release.RELEASE)['checks']
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    result = {'adopted': identity, 'base': base, 'package': str(target),
              'snapshots': sorted(merged_snapshots), 'rehearsals': sorted(merged_records),
              'checks': checks}
    if activate:
        activation = release.activate(root, target, identity)
        result |= {'activated': True, 'release': identity,
                   'previous': activation['previous'], 'serving': activation['serving']}
    return result


def verify_live(root, identity, url=None):
    """Post-publish gate: installed release verifies and, if given, is served."""
    root = Path(root)
    directory = root / 'releases' / identity
    report = release.verify(directory, identity, release.RELEASE)
    value = {'release': identity, 'installed': True, 'checks': report['checks'],
             'current': release.current(root) == identity}
    if url:
        from urllib.request import urlopen
        base = url.rstrip('/') + '/api/perchcape/'
        with urlopen(base + 'release', timeout=5) as response:
            status = json.load(response)
        with urlopen(base + 'rehearsals', timeout=5) as response:
            listed = json.load(response)
        served = sorted(listed.get('ids', []))
        expected = sorted(report['manifest']['rehearsals'])
        evidence = {'release': status.get('release'), 'readonly': status.get('readonly'),
                    'rehearsals': served, 'expected': expected}
        bundles = {}
        for key in served:
            with urlopen(base + f'rehearsals/{key}/bundle', timeout=5) as response:
                bundle = json.load(response)
            if bundle.get('snapshot', {}).get('id') != bundle.get('evidence', {}).get('inputs', {}).get('snapshot'):
                raise IntegrityError(f'运行中的辅助实例未提供 {key} 的原快照')
            bundles[key] = bool(bundle.get('snapshot'))
        value['live'] = evidence | {'bundles_with_snapshot': bundles}
        value['serving'] = (status.get('release') == identity and status.get('readonly') is True
                            and served == expected and all(bundles.values()))
        if not value['serving']:
            raise IntegrityError('运行中的辅助实例没有提供这个版本的全部证据')
    return value


def verify_export_file(path):
    import json as _json
    return release.verify_export(_json.loads(Path(path).read_bytes()))


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python3 -m perchcape.release_tool',
                                     description='栖岬 · 只读交接实例发布工具')
    sub = parser.add_subparsers(dest='command', required=True)

    build = sub.add_parser('package', help='从主实例状态目录生成发布包')
    build.add_argument('--root', type=Path, required=True)
    build.add_argument('--state', type=Path, required=True)
    build.add_argument('--rehearsal', action='append', default=None, metavar='ID')
    build.add_argument('--snapshot', action='append', default=None, metavar='ID')

    activate_parser = sub.add_parser('activate', help='校验发布包并切换 current')
    activate_parser.add_argument('--root', type=Path, required=True)
    activate_parser.add_argument('--package', type=Path, required=True)
    activate_parser.add_argument('--expect', default=None, metavar='ID')

    publish_parser = sub.add_parser('publish', help='生成发布包、校验并切换 current')
    publish_parser.add_argument('--root', type=Path, required=True)
    publish_parser.add_argument('--state', type=Path, required=True)
    publish_parser.add_argument('--rehearsal', action='append', default=None, metavar='ID')
    publish_parser.add_argument('--snapshot', action='append', default=None, metavar='ID')

    back = sub.add_parser('rollback', help='回到前一有效版本')
    back.add_argument('--root', type=Path, required=True)
    back.add_argument('--release', default=None, metavar='ID')

    adopt_parser = sub.add_parser('adopt', help='在主实例导出的证据包上生成并激活新版本')
    adopt_parser.add_argument('--root', type=Path, required=True)
    adopt_parser.add_argument('--bundle', type=Path, required=True)
    adopt_parser.add_argument('--base', default=None, metavar='ID')
    adopt_parser.add_argument('--no-activate', action='store_true')

    verify_parser = sub.add_parser('verify-live', help='发布后核对运行中的辅助实例')
    verify_parser.add_argument('--root', type=Path, required=True)
    verify_parser.add_argument('--release', required=True, metavar='ID')
    verify_parser.add_argument('--url', default=None, help='辅助实例地址，例如 http://127.0.0.1:9000')

    export_parser = sub.add_parser('verify-export', help='离线复算导出的合规证据')
    export_parser.add_argument('--file', type=Path, required=True)

    show = sub.add_parser('status', help='列出 current 与各版本的校验结果')
    show.add_argument('--root', type=Path, required=True)
    show.add_argument('--activation', action='store_true', help='只输出激活记录')

    args = parser.parse_args(argv)
    try:
        if args.command == 'status':
            value = release.status(args.root)
            if args.activation:
                value = value['activations']
        elif args.command == 'package':
            value = package(args.root, args.state, args.rehearsal, args.snapshot)
        elif args.command == 'activate':
            value = activate(args.root, args.package, args.expect)
        elif args.command == 'publish':
            value = publish(args.root, args.state, args.rehearsal, args.snapshot)
        elif args.command == 'adopt':
            value = adopt(args.root, args.bundle, args.base, not args.no_activate)
        elif args.command == 'verify-live':
            value = verify_live(args.root, args.release, args.url)
        elif args.command == 'verify-export':
            value = verify_export_file(args.file)
        else:
            value = release.rollback(args.root, args.release)
    except (InputError, IntegrityError, MissingError) as exc:
        print(_json({'error': str(exc), 'type': type(exc).__name__}), file=sys.stderr)
        return {'InputError': 2, 'MissingError': 3, 'IntegrityError': 4}[type(exc).__name__]
    print(_json(value))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

