"""Release envelopes for a read-only handover instance.

A *package* is a directory holding a canonical ``package.json`` manifest plus
``snapshots/<id>.json`` and ``rehearsals/<id>.json`` files copied from a
writable instance.  A *release* is the same directory renamed under
``ROOT/releases/<id>`` with the manifest also written as ``release.json``.
The release identifier is the SHA-256 of the manifest bytes, so a manifest can
never describe a different set of files than the one it was hashed with.

Layout served by an auxiliary instance::

    ROOT/current -> releases/<release-id>          (atomic symlink)
    ROOT/releases/<release-id>/release.json
    ROOT/releases/<release-id>/snapshots/<id>.json
    ROOT/releases/<release-id>/rehearsals/<id>.json
    ROOT/activations.json

Verification is a closure check, not a health check: every file in the
manifest must exist with a matching byte digest, every record's original
snapshot must be inside the release, and replaying the frozen inputs must
reproduce the frozen result.  A release that lacks an original snapshot is
rejected outright, so an instance can never serve results that reference a
snapshot it does not hold.
"""
import hashlib
import json
import os
from pathlib import Path

from . import RULESET
from .canonical import encode, fingerprint
from .errors import InputError, IntegrityError, MissingError
from .rehearsal import simulate
from .snapshot import read as read_snapshot

SCHEMA = 1
KINDS = ('snapshots', 'rehearsals')
PACKAGE = 'package.json'
RELEASE = 'release.json'
ACTIVATIONS = 'activations.json'
HEX = frozenset('0123456789abcdef')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid_key(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX


def _read(path, message):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError as exc:
        raise MissingError(message) from exc


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        with open(temporary, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def _sync_directory(path):
    if os.name != 'posix':
        return
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _files(directory):
    """Map ``<kind>/<name>`` to a byte digest, ``None`` for a malformed name."""
    result = {}
    for kind in KINDS:
        folder = Path(directory) / kind
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or path.suffix != '.json' or not valid_key(path.stem):
                result[f'{kind}/{path.name}'] = None
            else:
                result[f'{kind}/{path.name}'] = digest(path.read_bytes())
    return result


def _manifest(directory, name):
    raw = _read(Path(directory) / name, f'发布清单 {name} 缺失')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise IntegrityError(f'发布清单 {name} 无法解析') from exc
    if not isinstance(value, dict):
        raise IntegrityError(f'发布清单 {name} 必须是对象')
    if encode(value) != raw:
        raise IntegrityError(f'发布清单 {name} 不是规范编码')
    if value.get('schema') != SCHEMA:
        raise IntegrityError(f'发布清单版本必须是 {SCHEMA}')
    if value.get('ruleset') != RULESET:
        raise IntegrityError('发布清单的规约版本与当前实例不同')
    for kind in KINDS:
        entries = value.get(kind)
        if not isinstance(entries, list) or not all(valid_key(item) for item in entries):
            raise IntegrityError(f'发布清单 {kind} 必须是摘要列表')
        if entries != sorted(set(entries)):
            raise IntegrityError(f'发布清单 {kind} 必须排序且不含重复')
    return value


def manifest_for(snapshots, rehearsals):
    return dict(schema=SCHEMA, ruleset=RULESET,
                snapshots=sorted(set(snapshots)), rehearsals=sorted(set(rehearsals)))


def _record(directory, key):
    raw = _read(Path(directory) / 'rehearsals' / f'{key}.json', f'发布包不含预演档案 {key}')
    if digest(raw) != key:
        raise IntegrityError(f'预演档案 {key} 与内容摘要不同')
    try:
        record = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise IntegrityError(f'预演档案 {key} 无法解析') from exc
    if fingerprint(record) != key:
        raise IntegrityError(f'预演档案 {key} 不是规范内容')
    inputs, result = record.get('inputs'), record.get('result')
    if not isinstance(inputs, dict) or not isinstance(result, dict):
        raise IntegrityError(f'预演档案 {key} 缺少输入或结果')
    if inputs.get('ruleset') != RULESET:
        raise IntegrityError(f'预演档案 {key} 使用了不同的规则版本')
    if not valid_key(inputs.get('snapshot')):
        raise IntegrityError(f'预演档案 {key} 未绑定原快照')
    return record


def recompute(directory, key, record):
    """Replay one archived record from files inside the release."""
    snapshot_id = record['inputs']['snapshot']
    raw = _read(Path(directory) / 'snapshots' / f'{snapshot_id}.json',
                f'发布包不含原快照 {snapshot_id}')
    if digest(raw) != snapshot_id:
        raise IntegrityError(f'原快照 {snapshot_id} 与内容摘要不同')
    try:
        snapshot = read_snapshot(json.loads(raw))
        result = simulate(snapshot, record['inputs']['waves'], record['inputs']['pressure'])
    except (InputError, ValueError, KeyError, TypeError) as exc:
        raise IntegrityError(f'预演档案 {key} 无法复算：{exc}') from exc
    if result != record['result']:
        raise IntegrityError(f'预演档案 {key} 的复算结果与历史结果不同')
    return result


def verify(directory, expected=None, manifest_name=RELEASE, replay=True):
    """Verify a package or release directory as a complete evidence closure."""
    directory = Path(directory)
    expected = directory.name if expected is None else expected
    if not valid_key(expected):
        raise InputError('版本标识必须为 64 位十六进制摘要')
    raw = _read(directory / manifest_name, f'缺少发布清单 {manifest_name}')
    if digest(raw) != expected:
        raise IntegrityError('发布清单摘要与版本标识不同')
    manifest = _manifest(directory, manifest_name)
    expected_files = {f'{kind}/{key}.json' for kind in KINDS for key in manifest[kind]}
    actual = _files(directory)
    missing = sorted(expected_files - set(actual))
    extra = sorted(set(actual) - expected_files)
    if missing or extra:
        raise IntegrityError(f'发布包文件集合不完整：缺少 {missing}，多出 {extra}')
    for path, value in actual.items():
        if value != path.split('/')[1][:-5]:
            raise IntegrityError(f'发布文件 {path} 的摘要与文件名不同')
    records = {key: _record(directory, key) for key in manifest['rehearsals']}
    referenced = {record['inputs']['snapshot'] for record in records.values()}
    absent = sorted(referenced - set(manifest['snapshots']))
    if absent:
        raise IntegrityError(f'发布包缺少档案引用的原快照：{absent}')
    for snapshot_id in manifest['snapshots']:
        raw_snapshot = _read(directory / 'snapshots' / f'{snapshot_id}.json',
                             f'缺少原快照 {snapshot_id}')
        if digest(raw_snapshot) != snapshot_id:
            raise IntegrityError(f'原快照 {snapshot_id} 与内容摘要不同')
        try:
            read_snapshot(json.loads(raw_snapshot))
        except (InputError, ValueError) as exc:
            raise IntegrityError(f'原快照 {snapshot_id} 无法解析：{exc}') from exc
    if replay:
        for key, record in records.items():
            recompute(directory, key, record)
    return {'id': expected, 'manifest': manifest, 'records': records,
            'checks': {'manifest': True, 'files': True, 'closure': True, 'replay': replay}}


def build_package(target, snapshots, rehearsals):
    """Write a canonical package from frozen evidence and return its id.

    ``snapshots`` and ``rehearsals`` map content id to payload; ids are
    recomputed from canonical bytes, so a payload whose id does not match its
    content is refused before anything is written to the release root.
    """
    target = Path(target)
    target.mkdir(parents=True, exist_ok=False)
    for kind, items in (('snapshots', snapshots), ('rehearsals', rehearsals)):
        for key, payload in items.items():
            if not valid_key(key) or fingerprint(payload) != key:
                raise IntegrityError(f'{kind} 载荷与标识不一致')
            _write(target / kind / f'{key}.json', encode(payload))
    manifest = manifest_for(snapshots, rehearsals)
    raw = encode(manifest)
    _write(target / PACKAGE, raw)
    _write(target / RELEASE, raw)
    identity = digest(raw)
    verify(target, identity, RELEASE)
    return identity


def signature(directory):
    """Fingerprint every served file, used to detect changes after verify."""
    directory = Path(directory)
    files = _files(directory)
    manifest = directory / RELEASE
    if manifest.is_file():
        files[RELEASE] = digest(manifest.read_bytes())
    return tuple(sorted(files.items()))


def adopt_payload(bundle, base_snapshots=None, base_rehearsals=None):
    """Validate a bundle exported from the writable instance and merge it.

    The bundle must carry the record *and* the original snapshot.  A bundle
    with a result but no snapshot is refused rather than adopted, so the
    auxiliary instance never gains history it cannot reproduce.
    """
    if not isinstance(bundle, dict):
        raise InputError('采纳内容必须是对象')
    evidence, snapshot = bundle.get('evidence'), bundle.get('snapshot')
    if not isinstance(evidence, dict) or not isinstance(snapshot, dict):
        raise InputError('采纳内容必须同时包含 evidence 与 snapshot')
    record = {key: value for key, value in evidence.items() if key != 'id'}
    identity = fingerprint(record)
    if evidence.get('id') != identity:
        raise IntegrityError('采纳档案标识与内容摘要不同')
    snapshot_id = fingerprint({key: value for key, value in snapshot.items() if key != 'id'})
    if snapshot.get('id') not in (None, snapshot_id):
        raise IntegrityError('采纳快照标识与内容摘要不同')
    try:
        parsed = read_snapshot({key: value for key, value in snapshot.items() if key != 'id'})
    except InputError as exc:
        raise IntegrityError(f'采纳快照无法解析：{exc}') from exc
    inputs = record.get('inputs')
    if not isinstance(inputs, dict) or inputs.get('snapshot') != snapshot_id:
        raise IntegrityError('采纳档案未绑定随附的原快照')
    if inputs.get('ruleset') != RULESET:
        raise IntegrityError('采纳档案使用了不同的规则版本')
    try:
        replay = simulate(parsed, inputs['waves'], inputs['pressure'])
    except (KeyError, TypeError, ValueError) as exc:
        raise IntegrityError(f'采纳档案无法复算：{exc}') from exc
    if replay != record.get('result'):
        raise IntegrityError('采纳档案的复算结果与随附结果不同')
    snapshots = dict(base_snapshots or {})
    rehearsals = dict(base_rehearsals or {})
    if snapshot_id in snapshots and snapshots[snapshot_id] != parsed.data:
        raise IntegrityError('采纳快照与原快照内容冲突')
    if identity in rehearsals and rehearsals[identity] != record:
        raise IntegrityError('采纳档案与原档案内容冲突')
    snapshots[snapshot_id] = parsed.data
    rehearsals[identity] = record
    return snapshots, rehearsals


def verify_export(payload):
    """Recompute a downloaded compliance export without any server state.

    Accepts one self-verifying evidence export or an aggregate export that
    bundles several.  Embedded snapshot and record bytes are re-identified,
    the ruleset is checked, and the rehearsal is replayed from the snapshot
    carried in the download, not from anything still on disk.
    """
    if not isinstance(payload, dict):
        raise InputError('导出内容必须是对象')
    if 'entries' in payload:
        entries = payload['entries']
        if not isinstance(entries, list):
            raise InputError('汇总导出的 entries 必须是数组')
        results = [verify_export(entry.get('bundle', entry)) for entry in entries]
        return {'schema': SCHEMA, 'ruleset': RULESET, 'kind': 'aggregate',
                'release': payload.get('release'), 'count': len(results),
                'verified': bool(results) and all(row['verified'] for row in results),
                'entries': results}
    evidence, snapshot = payload.get('evidence'), payload.get('snapshot')
    if not isinstance(evidence, dict) or not isinstance(snapshot, dict):
        raise InputError('单份导出必须同时包含 evidence 与 snapshot')
    record = {key: value for key, value in evidence.items() if key not in ('id', 'release')}
    identity = fingerprint(record)
    if evidence.get('id') != identity:
        raise IntegrityError('导出档案标识与内容摘要不同')
    snapshot_data = {key: value for key, value in snapshot.items() if key not in ('id', 'release')}
    snapshot_id = fingerprint(snapshot_data)
    if snapshot.get('id') != snapshot_id:
        raise IntegrityError('导出快照标识与内容摘要不同')
    inputs = record.get('inputs')
    if not isinstance(inputs, dict) or inputs.get('snapshot') != snapshot_id:
        raise IntegrityError('导出档案未绑定随附的原快照')
    if inputs.get('ruleset') != RULESET:
        raise IntegrityError('导出档案使用了不同的规则版本')
    parsed = read_snapshot(snapshot_data)
    result = simulate(parsed, inputs['waves'], inputs['pressure'])
    if result != record.get('result'):
        raise IntegrityError('导出档案复算结果与随附结果不同')
    digests = payload.get('digests') or {}
    expected = {'evidence': identity, 'snapshot': snapshot_id,
                'result': fingerprint(record['result'])}
    for name, value in expected.items():
        if name in digests and digests[name] != value:
            raise IntegrityError(f'导出 {name} 摘要与内容不符')
    return {'schema': SCHEMA, 'ruleset': RULESET, 'kind': 'evidence',
            'release': payload.get('release'), 'evidence': identity,
            'snapshot': snapshot_id, 'matches': True, 'digests': expected,
            'verified': True}


def payloads(directory, manifest):
    """Load the canonical JSON payloads a manifest describes."""
    directory = Path(directory)
    snapshots = {key: json.loads((directory / 'snapshots' / f'{key}.json').read_bytes())
                 for key in manifest['snapshots']}
    rehearsals = {key: json.loads((directory / 'rehearsals' / f'{key}.json').read_bytes())
                  for key in manifest['rehearsals']}
    return snapshots, rehearsals


def _load_activations(root):
    path = Path(root) / ACTIVATIONS
    if not path.exists():
        return {'schema': SCHEMA, 'sequence': 0, 'entries': []}
    try:
        value = json.loads(path.read_bytes())
    except (ValueError, UnicodeError) as exc:
        raise IntegrityError('激活记录无法解析') from exc
    if not isinstance(value, dict) or not isinstance(value.get('entries'), list):
        raise IntegrityError('激活记录格式不正确')
    return value


def _log(root, action, release, previous):
    log = _load_activations(root)
    entry = {'sequence': len(log['entries']) + 1, 'action': action,
             'release': release, 'previous': previous}
    log['entries'].append(entry)
    log['sequence'] = entry['sequence']
    _write(Path(root) / ACTIVATIONS, encode(log))
    return entry


def current(root):
    """Return the release id the ``current`` pointer resolves to."""
    link = Path(root) / 'current'
    try:
        target = link.resolve(strict=True)
    except (FileNotFoundError, RuntimeError) as exc:
        raise MissingError('没有已激活的发布，请先执行发布') from exc
    return target.name


def current_directory(root):
    """Resolve ``current`` to the verified-by-caller release directory."""
    link = Path(root) / 'current'
    if not link.exists() and not link.is_symlink():
        raise MissingError('没有已激活的发布，请先执行发布')
    try:
        directory = link.resolve(strict=True)
    except (FileNotFoundError, RuntimeError) as exc:
        raise MissingError('current 指向不存在的发布') from exc
    if not valid_key(directory.name) or not directory.is_dir():
        raise MissingError('current 未指向规范的发布目录')
    return directory


def _switch(root, identity):
    root = Path(root)
    link = root / 'current'
    temporary = root / f'.current.{os.getpid()}.tmp'
    temporary.unlink(missing_ok=True)
    try:
        os.symlink(Path('releases') / identity, temporary)
        os.replace(temporary, link)
    finally:
        temporary.unlink(missing_ok=True)
    _sync_directory(root)


def activate(root, package_dir, expected=None, action='publish'):
    """Publish a verified package and atomically point ``current`` at it."""
    root = Path(root)
    package_dir = Path(package_dir)
    identity = verify(package_dir, expected, RELEASE)
    releases = root / 'releases'
    releases.mkdir(parents=True, exist_ok=True)
    final = releases / identity['id']
    if final.exists():
        verify(final, identity['id'], RELEASE)
    else:
        staging = releases / f'.stage-{identity["id"]}.{os.getpid()}'
        if staging.exists():
            import shutil
            shutil.rmtree(staging)
        staging.mkdir()
        for kind in KINDS:
            (staging / kind).mkdir()
            for key in identity['manifest'][kind]:
                source = package_dir / kind / f'{key}.json'
                _write(staging / kind / f'{key}.json', source.read_bytes())
        _write(staging / RELEASE, (package_dir / RELEASE).read_bytes())
        _sync_directory(staging / 'snapshots')
        _sync_directory(staging / 'rehearsals')
        os.replace(staging, final)
        _sync_directory(releases)
    link = root / 'current'
    previous = current(root) if link.exists() or link.is_symlink() else None
    if previous == identity['id']:
        previous = None
    _switch(root, identity['id'])
    if verify(final, identity['id'], RELEASE)['checks'] != identity['checks']:
        if previous is not None:
            _switch(root, previous)
        else:
            link.unlink(missing_ok=True)
        raise IntegrityError('激活后复验失败，已恢复到前一版本')
    entry = _log(root, action, identity['id'], previous)
    return {'release': identity['id'], 'previous': previous,
            'manifest': identity['manifest'], 'activation': entry,
            'checks': identity['checks'], 'serving': current(root) == identity['id']}


def previous(root, exclude=None):
    """Newest earlier release that still verifies in full, else ``None``."""
    root = Path(root)
    active = current(root)
    log = _load_activations(root)
    seen = []
    for entry in reversed(log['entries']):
        identity = entry['release']
        if identity in seen or identity == active or identity == exclude:
            continue
        seen.append(identity)
        directory = root / 'releases' / identity
        if not directory.is_dir():
            continue
        try:
            verify(directory, identity, RELEASE)
        except (MissingError, IntegrityError):
            continue
        return identity
    return None


def rollback(root, target=None):
    """Move ``current`` back to a previously verified release."""
    root = Path(root)
    active = current(root)
    target = previous(root) if target is None else target
    if target is None:
        raise MissingError('没有可回退的前一有效版本')
    if target == active:
        raise InputError('不能回退到当前版本')
    report = verify(root / 'releases' / target, target, RELEASE)
    _switch(root, target)
    entry = _log(root, 'rollback', target, active)
    return {'release': target, 'previous': active, 'manifest': report['manifest'],
            'activation': entry, 'checks': report['checks']}


def status(root):
    root = Path(root)
    result = {'root': str(root), 'current': None, 'releases': [], 'activations': []}
    try:
        result['current'] = current(root)
    except MissingError:
        pass
    releases = root / 'releases'
    if releases.is_dir():
        for directory in sorted(releases.iterdir()):
            if not directory.is_dir() or not valid_key(directory.name):
                continue
            row = {'release': directory.name, 'valid': False, 'rehearsals': 0, 'snapshots': 0}
            try:
                report = verify(directory, directory.name, RELEASE, replay=False)
                row.update(valid=True, rehearsals=len(report['manifest']['rehearsals']),
                           snapshots=len(report['manifest']['snapshots']))
            except (MissingError, IntegrityError) as exc:
                row['reason'] = str(exc)
            row['current'] = directory.name == result['current']
            result['releases'].append(row)
    try:
        result['activations'] = _load_activations(root)['entries']
    except IntegrityError as exc:
        result['activation_error'] = str(exc)
    return result


def evidence(directory, identity, record):
    """Self-verifying compliance export for one recorded rehearsal."""
    snapshot_id = record['inputs']['snapshot']
    raw_record = (Path(directory) / 'rehearsals' / f'{identity}.json').read_bytes()
    raw_snapshot = (Path(directory) / 'snapshots' / f'{snapshot_id}.json').read_bytes()
    raw_release = (Path(directory) / RELEASE).read_bytes()
    result = recompute(directory, identity, record)
    return {
        'schema': SCHEMA,
        'ruleset': RULESET,
        'release': Path(directory).name,
        'evidence': {'id': identity, **record},
        'snapshot': {'id': snapshot_id, **read_snapshot(json.loads(raw_snapshot)).data},
        'digests': {'release': digest(raw_release), 'evidence': digest(raw_record),
                    'snapshot': digest(raw_snapshot), 'result': fingerprint(record['result'])},
        'replay': {'matches': result == record['result'], 'result': result},
        'verified': result == record['result'] and digest(raw_snapshot) == snapshot_id,
    }


def compliance(directory, records):
    """One exportable archive covering every verified rehearsal in a release."""
    directory = Path(directory)
    files = _files(directory)
    entries = []
    for identity in sorted(records):
        export = evidence(directory, identity, records[identity])
        entries.append({
            'evidence': export['evidence']['id'],
            'snapshot': export['snapshot']['id'],
            'snapshot_label': export['snapshot']['label'],
            'status': export['evidence']['result']['status'],
            'result_digest': export['digests']['result'],
            'evidence_digest': export['digests']['evidence'],
            'snapshot_digest': export['digests']['snapshot'],
            'replay_matches': export['replay']['matches'],
            'verified': export['verified'],
            'bundle': export,
        })
    verified = bool(entries) and all(entry['verified'] and entry['replay_matches'] for entry in entries)
    return {
        'schema': SCHEMA,
        'ruleset': RULESET,
        'release': directory.name,
        'release_digest': digest((directory / RELEASE).read_bytes()),
        'files': files,
        'entries': entries,
        'count': len(entries),
        'verified': verified,
    }

