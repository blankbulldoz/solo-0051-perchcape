"""Read-only serving of one verified release.

Every request resolves ``current`` and verifies the release it points at
before serving from it: canonical manifest digest, exact file set, per-file
byte digest, snapshot closure, and replay of every record.  A release is
verified once per (release id, file signature) pair; if a served file changes
after verification the request fails instead of returning bytes the check did
not cover.  An incomplete release is reported as an integrity error and never
partially served; recovery is an explicit rollback, never a silent fallback.

There is no route that returns a result without the original snapshot it was
computed from, and no route accepts a write.  The release id appears in every
response, so a reader can never claim history from a release it does not hold.
"""
import json

from . import RULESET, release
from .errors import IntegrityError, MethodNotAllowed, MissingError
from .snapshot import read as read_snapshot


class ReadOnlyAPI:
    def __init__(self, root):
        self.root = root
        self._cache = {}
        self.view()

    def _resolve(self):
        directory = release.current_directory(self.root)
        signature = release.signature(directory)
        key = (directory.name, signature)
        if key not in self._cache:
            self._cache[key] = release.verify(directory, directory.name, release.RELEASE)
        report = self._cache[key]
        return directory, report['manifest'], report['records']

    def view(self):
        self.release_dir, self.manifest, self.records = self._resolve()
        return self.release_dir, self.manifest, self.records

    def status(self):
        directory, manifest, records = self.view()
        return {'readonly': True, 'ruleset': RULESET, 'release': directory.name,
                'snapshots': manifest['snapshots'], 'rehearsals': sorted(records),
                'verified': True}

    def route(self, verb, route, raw=None):
        if verb != 'GET':
            raise MethodNotAllowed('辅助实例只读，不接受快照或预演写入')
        directory, manifest, records = self.view()
        if route == 'health':
            return {'status': 'ok', 'readonly': True, 'release': directory.name}
        if route == 'release':
            return self.status()
        if route == 'rehearsals':
            return {'ids': sorted(records), 'release': directory.name}
        if route == 'snapshots':
            return {'ids': manifest['snapshots'], 'release': directory.name}
        if route == 'evidence':
            return release.compliance(directory, records)
        group, _, key = route.partition('/')
        if group == 'snapshots' and key:
            return self._snapshot(directory, manifest, key)
        if group == 'rehearsals' and key:
            identity, _, action = key.partition('/')
            if identity not in records:
                raise MissingError(f'已发布证据中找不到 {identity}')
            operations = {'': self._get, 'bundle': self._bundle,
                          'replay': self._replay, 'evidence': self._evidence}
            if action in operations:
                return operations[action](directory, records, identity)
        raise MissingError('接口不存在')

    def _snapshot(self, directory, manifest, key):
        if key not in manifest['snapshots']:
            raise MissingError(f'已发布快照中找不到 {key}')
        path = directory / 'snapshots' / f'{key}.json'
        try:
            data = read_snapshot(json.loads(path.read_bytes())).data
        except FileNotFoundError as exc:
            raise IntegrityError(f'已发布快照 {key} 不再位于当前证据包中') from exc
        return {'id': key, **data}

    def _get(self, directory, records, identity):
        return {'id': identity, **records[identity], 'release': directory.name}

    def _bundle(self, directory, records, identity):
        record = records[identity]
        manifest = {'snapshots': [record['inputs']['snapshot']]}
        return {'release': directory.name,
                'evidence': {'id': identity, **record},
                'snapshot': self._snapshot(directory, manifest, record['inputs']['snapshot'])}

    def _replay(self, directory, records, identity):
        record = records[identity]
        result = release.recompute(directory, identity, record)
        return {'id': identity, 'matches': result == record['result'],
                'result': result, 'release': directory.name}

    def _evidence(self, directory, records, identity):
        return release.evidence(directory, identity, records[identity])
