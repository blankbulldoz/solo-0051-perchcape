"""Frozen handover manifests and resumable evidence packages.

A handover freezes a *selection* of rehearsal archives at one moment in time.
Rehearsals keep being written afterwards, but the manifest never changes: it is
content-addressed and stored through the same immutable store as snapshots and
rehearsals.  The generated package stores each shared snapshot only once and is
a deterministic, uncompressed ZIP so byte ranges remain restart-safe.
"""
import hashlib
import io
import zipfile

from . import RULESET
from .canonical import encode, fingerprint
from .errors import InputError, IntegrityError, RangeError
from .fields import array, obj, text


KIND = 'handovers'
FORMAT = 'perchcape-handover-1'

# Folded into every package so the receiving side needs nothing but Python 3.11
# to prove that the selection arrived complete and to replay any archive.
VERIFIER = r'''#!/usr/bin/env python3
"""Offline verifier for a Perchcape handover package (perchcape-handover-1).

Usage:
    python3 verify_handover.py PACKAGE.zip [--replay ID]

Without --replay every member is checked against the manifest hashes.
With --replay ID the named rehearsal archive is recomputed from the shared
snapshot embedded in the package and compared with the archived result.
"""
import hashlib
import json
import sys
import zipfile

RULESET = 'perchcape-1'


def fail(message):
    print(f'FAIL {message}', file=sys.stderr)
    raise SystemExit(1)


def main():
    if len(sys.argv) < 2:
        fail('用法: verify_handover.py PACKAGE.zip [--replay ID]')
    package = sys.argv[1]
    replay_id = None
    if len(sys.argv) == 4 and sys.argv[2] == '--replay':
        replay_id = sys.argv[3]
    elif len(sys.argv) != 2:
        fail('参数不合法')
    try:
        archive = zipfile.ZipFile(package)
        names = set(archive.namelist())
        if 'handover.json' not in names:
            fail('缺少 handover.json')
        manifest = json.loads(archive.read('handover.json'))
        if manifest.get('format') != 'perchcape-handover-1':
            fail('交接包格式版本不受支持')
        members = {entry['path']: entry for entry in manifest['members']}
        if set(members) != (names - {'handover.json', 'verify_handover.py'}):
            fail('成员清单与包内文件不一致')

        seen_snapshots = set()
        for path, entry in sorted(members.items()):
            raw = archive.read(path)
            digest = hashlib.sha256(raw).hexdigest()
            if digest != entry['sha256']:
                fail(f'{path} 摘要不符: {digest}')
            try:
                loaded = json.loads(raw)
            except (ValueError, UnicodeError) as exc:
                fail(f'{path} 不是合法 JSON: {exc}')
            if fingerprint(loaded) != entry['id']:
                fail(f'{path} 内容摘要与标识不同')
            if entry['kind'] == 'snapshots':
                seen_snapshots.add(entry['id'])
    except (OSError, zipfile.BadZipFile) as exc:
        fail(f'无法读取交接包: {exc}')

    referenced = set(manifest['snapshots'])
    if referenced != seen_snapshots:
        fail('共用快照集合与档案引用不闭合')
    total = sum(entry['size'] for entry in members.values())
    if total != manifest.get('member_bytes'):
        fail('成员字节总数与清单记录不同')
    print(f'OK {len(manifest["rehearsals"])} 份档案、{len(referenced)} 份共享快照、'
          f'{total} 字节均已核对')

    if replay_id is None:
        return
    rehearsal_ids = {entry['id'] for entry in manifest['rehearsals']}
    if replay_id not in rehearsal_ids:
        fail(f'档案 {replay_id} 不在交接清单内')
    try:
        record = json.loads(archive.read(f'rehearsals/{replay_id}.json'))
        snapshot_id = record['inputs']['snapshot']
        if snapshot_id not in referenced:
            fail(f'档案引用的快照 {snapshot_id} 不在包内')
        snapshot = json.loads(archive.read(f'snapshots/{snapshot_id}.json'))
        from perchcape import rehearsal as engine
        from perchcape.snapshot import Snapshot
    except (KeyError, OSError, ValueError) as exc:
        fail(f'复算输入读取失败: {exc}')
    except ImportError as exc:
        fail(f'复算需要栖岬规则库 perchcape: {exc}')
    if record['inputs']['ruleset'] != RULESET:
        fail('档案使用了不同的规则版本，无法复算')
    result = engine.simulate(Snapshot(snapshot), record['inputs']['waves'],
                             record['inputs']['pressure'])
    if result != record['result']:
        fail('复算结果与历史结论不同')
    print(f'OK {replay_id[:12]} 复算与历史结论一致')


def fingerprint(value):
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
        allow_nan=False).encode('utf-8')).hexdigest()


if __name__ == '__main__':
    main()
'''.encode('utf-8')


def _key_list(value, field):
    items = array(value, field)
    result = []
    for item in items:
        key = text(item, field)
        if len(key) != 64 or any(ch not in '0123456789abcdef' for ch in key):
            raise InputError(f'{field} 必须是 64 位十六进制摘要')
        result.append(key)
    if len(set(result)) != len(result):
        raise InputError(f'{field} 不能包含重复选择')
    if not result:
        raise InputError(f'{field} 至少选择一份档案')
    return sorted(result)


class Handover:
    def __init__(self, archive):
        self.archive = archive
        self.store = archive.store

    def create(self, raw):
        """Freeze the selected rehearsal ids and the snapshots they share."""
        data = obj(raw, '交接请求')
        rehearsal_ids = _key_list(data.get('rehearsals'), 'rehearsals')
        label = text(data.get('label', '交接证据包'), '交接标记')
        snapshots = []
        rehearsal_entries = []
        # Touch every member up front: a missing archive is 404, a member that
        # can no longer be parsed or whose digest drifted is 409.  The frozen
        # manifest therefore only ever covers evidence that still reads back.
        for rehearsal_id in rehearsal_ids:
            record = self.archive.get(rehearsal_id)
            snapshot_id = record['inputs']['snapshot']
            self.archive.input(snapshot_id)
            if snapshot_id not in snapshots:
                snapshots.append(snapshot_id)
            rehearsal_entries.append({'id': rehearsal_id, 'snapshot': snapshot_id})
        snapshots.sort()
        manifest = {'format': FORMAT, 'ruleset': RULESET, 'label': label,
                    'rehearsals': rehearsal_entries, 'snapshots': snapshots}
        manifest['id'] = fingerprint(manifest)
        self.store.put(KIND, manifest['id'], manifest)
        return self.status(manifest['id'])

    def get(self, key):
        payload = self.store.get(KIND, key)
        if fingerprint({k: v for k, v in payload.items() if k != 'id'}) != key:
            raise IntegrityError('交接清单摘要与引用不同')
        if payload.get('format') != FORMAT:
            raise IntegrityError('交接清单格式版本不受支持')
        return payload

    def list(self):
        return {'ids': self.store.keys(KIND)}

    def _member_raw(self, kind, key):
        value = self.store.get(kind, key)
        if fingerprint(value) != key:
            raise IntegrityError(f'证据 {key} 内容摘要与标识不同')
        return encode(value)

    def build(self, key):
        """Assemble the deterministic package and describe every member."""
        manifest = self.get(key)
        stream = io.BytesIO()
        members = []
        with zipfile.ZipFile(stream, 'w', zipfile.ZIP_STORED) as package:
            for kind, ids in (('snapshots', manifest['snapshots']),
                              ('rehearsals', [entry['id'] for entry in manifest['rehearsals']])):
                for member_id in ids:
                    raw = self._member_raw(kind, member_id)
                    path = f'{kind}/{member_id}.json'
                    self._write(package, path, raw)
                    members.append({'kind': kind, 'id': member_id, 'path': path,
                                    'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
            self._write(package, 'verify_handover.py', VERIFIER)
            header = {k: v for k, v in manifest.items() if k != 'id'}
            header = {**header, 'id': key, 'package_format': 'zip',
                      'compression': 'stored', 'members': members,
                      'member_bytes': sum(entry['size'] for entry in members)}
            self._write(package, 'handover.json', encode(header))
        return stream.getvalue(), header

    @staticmethod
    def _write(package, name, raw):
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        info.external_attr = (0o755 if name == 'verify_handover.py' else 0o644) << 16
        package.writestr(info, raw)

    def status(self, key):
        """Lightweight view of the frozen selection, without package bytes."""
        manifest = self.get(key)
        blob, header = self.build(key)
        return {'id': key, 'format': manifest['format'], 'label': manifest['label'],
                'ruleset': manifest['ruleset'], 'rehearsals': manifest['rehearsals'],
                'snapshots': manifest['snapshots'], 'members': header['members'],
                'size': len(blob)}

    def package(self, key):
        # Rebuild on every request so a member that became unreadable or whose
        # digest drifted surfaces as 409 instead of being served from a stale
        # buffer.  Builds are deterministic, so byte ranges stay restart-safe.
        blob, _ = self.build(key)
        return blob

    def slice(self, key, header):
        """Resolve a Range header against the frozen package bytes."""
        blob = self.package(key)
        total = len(blob)
        if not header or not header.startswith('bytes='):
            return 200, blob, None
        spec = header[len('bytes='):].strip()
        if ',' in spec:
            raise RangeError('只支持单一连续字节区间')
        if '-' not in spec:
            raise RangeError('Range 区间无法解析')
        start_text, _, end_text = spec.partition('-')
        try:
            if start_text == '':
                length = int(end_text)
                if length <= 0:
                    raise ValueError
                start, end = max(0, total - length), total - 1
            elif end_text == '':
                start, end = int(start_text), total - 1
            else:
                start, end = int(start_text), int(end_text)
        except ValueError as exc:
            raise RangeError('Range 区间无法解析') from exc
        if start < 0 or end < start or start >= total:
            raise RangeError(f'可选区间为 0–{total - 1}')
        end = min(end, total - 1)
        return 206, blob[start:end + 1], (start, end, total)
