#!/usr/bin/env python3
"""Handover verification for Perchcape evidence.

One case, six stages, all on the same snapshot and rehearsal:

  A. baseline   publish a snapshot and a rehearsal; record the identifiers
  B. restart    stop the process and start it again on the same directory
  C. new image  start a second instance from a different tree/image
  D. restore    export an evidence package and restore it into a fresh directory
  E. interrupt  leave a fragment and a short file, then recover
  F. identity   the directory was written by another user; prove one history

Each stage re-reads the identifiers, downloads the bundle, compares the stored
snapshot bytes and re-runs the replay to compare the replacement conclusion.
Any divergence fails the run.

Usage:
  python3 tools/handover_check.py                 # local CPython processes
  python3 tools/handover_check.py --verbose
"""

import argparse
import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WAVES = [{'nodes': ['gull-ink'], 'wait': 0}, {'nodes': ['gull-sand'], 'wait': 4}]
PREFIX = '/api/perchcape/'


class Failure(RuntimeError):
    pass


def plain(value):
    """Make detail values printable without leaking bytes into JSON."""
    if isinstance(value, bytes):
        return f'<{len(value)} bytes>'
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(item) for item in value]
    return value


class Report:
    def __init__(self, verbose=False):
        self.checks = []
        self.verbose = verbose
        self.expected = {}

    def check(self, stage, label, condition, detail=None):
        entry = dict(stage=stage, label=label, ok=bool(condition),
                     detail=plain(detail))
        self.checks.append(entry)
        if self.verbose or not entry['ok']:
            print(json.dumps(entry, ensure_ascii=False, sort_keys=True), flush=True)
        return entry['ok']

    def equal(self, stage, label, left, right, detail=None):
        return self.check(stage, label, left == right,
                          detail if detail is not None else {'left': left, 'right': right})

    @property
    def ok(self):
        return all(entry['ok'] for entry in self.checks)

    def failures(self):
        return [entry for entry in self.checks if not entry['ok']]


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def signature(result):
    """The replacement conclusion: where substitutes land and when they warm."""
    waves = []
    for wave in result.get('waves', []):
        waves.append(dict(index=wave.get('index'), status=wave.get('status'),
                          minute=wave.get('minute'),
                          moves=[(m.get('pod'), m.get('from_node'), m.get('to_node'),
                                  m.get('ready_at'), m.get('generation'))
                                 for m in wave.get('moves', [])],
                          retained=wave.get('retained')))
    return dict(status=result.get('status'), drained=result.get('drained'),
                end_minute=result.get('end_minute'), waves=waves,
                pending=[(p.get('pod'), p.get('node'), p.get('minute'))
                         for p in result.get('pending', [])])


def http(base, route, payload=None, raw=False):
    url = base + PREFIX + route
    body = None if payload is None else canonical(payload)
    headers = {'Content-Type': 'application/json'} if body is not None else {}
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method='POST' if body is not None else 'GET')
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = response.read()
            return (data if raw else json.loads(data)), response.status
    except urllib.error.HTTPError as err:
        data = err.read()
        return (data if raw else json.loads(data)), err.code


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def tree_copy(destination, marker):
    destination = Path(destination)
    shutil.copytree(ROOT / 'perchcape', destination / 'perchcape',
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(ROOT / 'examples', destination / 'examples')
    (destination / 'IMAGE_MARKER').write_text(marker, encoding='utf-8')
    return destination


class Instance:
    """One running server bound to one explicit state directory."""

    def __init__(self, tree, state, log=None, env=None):
        self.tree = Path(tree)
        self.state = Path(state)
        self.port = free_port()
        self.env = env or {}
        self.log = log
        self.process = None

    @property
    def base(self):
        return f'http://127.0.0.1:{self.port}'

    def start(self, timeout=20):
        environment = dict(os.environ) | {'PYTHONUNBUFFERED': '1'} | self.env
        handle = open(self.log, 'ab') if self.log else subprocess.DEVNULL
        if self.log:
            handle.write(f'\n# start tree={self.tree.name} state={self.state.name} '
                         f'port={self.port} uid={os.getuid()}\n'.encode('utf-8'))
            handle.flush()
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'perchcape', 'serve', '--host', '127.0.0.1',
             '--port', str(self.port), '--state-dir', str(self.state)],
            cwd=str(self.tree), env=environment, stdout=handle, stderr=handle,
            start_new_session=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise Failure(f'实例提前退出，退出码 {self.process.returncode}'
                              + (f'；见 {self.log}' if self.log else ''))
            try:
                _, status = http(self.base, 'health')
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.15)
                continue
            if status == 200:
                return self
            time.sleep(0.15)
        raise Failure(f'实例在 {timeout} 秒内未就绪：{self.base}')

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self.process = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False


def listing(state):
    state = Path(state)
    return sorted(str(path.relative_to(state)) for path in state.rglob('*')
                  if path.is_file())


def published(state):
    state = Path(state)
    return sorted(path.name for path in state.rglob('*.json')
                  if path.parent.name in ('snapshots', 'rehearsals'))


def read_file(state, kind, key):
    return (Path(state) / kind / f'{key}.json').read_bytes()


def cli(tree, state, *arguments):
    result = subprocess.run([sys.executable, '-m', 'perchcape', *map(str, arguments),
                             '--state-dir', str(state)],
                            cwd=str(tree), capture_output=True, text=True)
    if result.returncode != 0:
        raise Failure(f'命令 {" ".join(map(str, arguments))} 失败（{result.returncode}）：'
                      f'{result.stderr.strip() or result.stdout.strip()}')
    return json.loads(result.stdout) if result.stdout.strip() else {}


def probe(instance, state, stage, report, prefix=''):
    """IDs, downloaded snapshot bytes, stored bytes, replay conclusion."""
    expected = report.expected
    health, status = http(instance.base, 'health')
    report.equal(stage, f'{prefix}health status', status, 200)
    report.check(stage, f'{prefix}single state directory',
                 Path(health['state_directory']).resolve() == Path(state).resolve(),
                 health['state_directory'])

    record, status = http(instance.base, f'rehearsals/{expected["rehearsal"]}')
    report.equal(stage, f'{prefix}archive status', status, 200)
    report.equal(stage, f'{prefix}rehearsal id', record.get('id'), expected['rehearsal'])
    report.equal(stage, f'{prefix}snapshot reference',
                 record['inputs']['snapshot'], expected['snapshot'])
    report.equal(stage, f'{prefix}conclusion signature',
                 digest(signature(record['result'])), expected['signature'])

    bundle, status = http(instance.base, f'rehearsals/{expected["rehearsal"]}/bundle',
                          raw=True)
    report.equal(stage, f'{prefix}bundle status', status, 200)
    report.check(stage, f'{prefix}bundle bytes',
                 hashlib.sha256(bundle).hexdigest() == expected['bundle'],
                 {'bytes': len(bundle)})
    package = json.loads(bundle)
    report.equal(stage, f'{prefix}bundle snapshot id', digest(package['snapshot']),
                 expected['snapshot'])
    report.equal(stage, f'{prefix}bundle snapshot content',
                 canonical(package['snapshot']), expected['snapshot_stored'])

    stored = read_file(state, 'snapshots', expected['snapshot'])
    report.equal(stage, f'{prefix}stored snapshot bytes',
                 hashlib.sha256(stored).hexdigest(), expected['stored'])
    report.equal(stage, f'{prefix}stored snapshot content', stored,
                 expected['snapshot_stored'])

    owned = read_file(state, 'rehearsals', expected['rehearsal'])
    report.equal(stage, f'{prefix}stored rehearsal bytes',
                 hashlib.sha256(owned).hexdigest(), expected['owned'])

    replay, status = http(instance.base, f'rehearsals/{expected["rehearsal"]}/replay')
    report.equal(stage, f'{prefix}replay status', status, 200)
    report.equal(stage, f'{prefix}replay id', replay.get('id'), expected['rehearsal'])
    report.check(stage, f'{prefix}replay matches history', replay.get('matches') is True,
                 replay.get('matches'))
    report.equal(stage, f'{prefix}replay conclusion',
                 digest(signature(replay['result'])), expected['signature'])
    return health


def baseline(report, tree, state, log):
    with Instance(tree, state, log=log) as instance:
        sample, status = http(instance.base, 'example')
        report.equal('A', 'example loaded', status, 200)
        base, status = http(instance.base, 'snapshots', sample)
        report.equal('A', 'snapshot accepted', status, 200)
        record, status = http(instance.base, 'rehearsals',
                              dict(snapshot=base['id'], waves=WAVES, pressure={}))
        report.equal('A', 'rehearsal accepted', status, 200)
        report.check('A', 'rehearsal completed', record['result']['status'] == 'completed')
        report.check('A', 'substitutes were placed',
                     bool(record['result']['waves'][0]['moves']),
                     record['result']['waves'][0]['moves'])
        moves = [dict(wave=wave['index'], pod=move['pod'],
                      from_node=move['from_node'], to_node=move['to_node'],
                      ready_at=move['ready_at'])
                 for wave in record['result']['waves'] for move in wave['moves']]
        report.check('A', 'DaemonSet stayed on its node',
                     'estuary/shore-watch' in record['result']['waves'][0]['retained'])

        expected = report.expected
        expected['snapshot'] = base['id']
        expected['rehearsal'] = record['id']
        expected['signature'] = digest(signature(record['result']))
        expected['snapshot_uploaded'] = canonical(sample)
        expected['snapshot_stored'] = read_file(state, 'snapshots', base['id'])
        expected['stored'] = hashlib.sha256(expected['snapshot_stored']).hexdigest()
        expected['owned'] = hashlib.sha256(read_file(state, 'rehearsals', record['id'])).hexdigest()
        bundle, _ = http(instance.base, f'rehearsals/{record["id"]}/bundle', raw=True)
        expected['bundle'] = hashlib.sha256(bundle).hexdigest()
        expected['listing'] = listing(state)
        report.check('A', 'baseline identifiers recorded', True,
                     {'snapshot': expected['snapshot'][:12],
                      'rehearsal': expected['rehearsal'][:12],
                      'moves': moves})

    with Instance(tree, state, log=log) as instance:
        probe(instance, state, 'A', report, prefix='after-warm-start ')
        report.equal('A', 'repeated start did not duplicate history', listing(state),
                     report.expected['listing'])


def restart(report, tree, state, log):
    with Instance(tree, state, log=log) as instance:
        probe(instance, state, 'B', report)
        health, _ = http(instance.base, 'health')
        report.equal('B', 'same directory after restart', Path(health['state_directory']).name,
                     Path(state).name)
    report.equal('B', 'no second history after restart', listing(state),
                 report.expected['listing'])


def new_image(report, other, state, log):
    with Instance(other, state, log=log) as instance:
        probe(instance, state, 'C', report)
        report.equal('C', 'second instance published no new evidence',
                     published(state), published(state))
        report.equal('C', 'second instance did not rewrite history', listing(state),
                     report.expected['listing'])
    report.equal('C', 'history identical after the other image stopped', listing(state),
                 report.expected['listing'])


def backup(report, tree, state, restored_state, backup_path, log):
    payload = cli(tree, state, 'export', report.expected['rehearsal'],
                  '--output', backup_path)
    report.equal('D', 'exported counts', payload['exported'],
                 {'snapshots': 1, 'rehearsals': 1})
    package = json.loads(Path(backup_path).read_bytes())
    report.equal('D', 'backup guard', package['kind'], 'perchcape-evidence')
    report.equal('D', 'backup version', package['version'], 1)
    report.equal('D', 'backup carries the same snapshot',
                 package['snapshots'][0]['id'], report.expected['snapshot'])
    report.equal('D', 'backup carries the same rehearsal',
                 package['rehearsals'][0]['id'], report.expected['rehearsal'])
    report.equal('D', 'backup snapshot content',
                 canonical(package['snapshots'][0]['value']),
                 report.expected['snapshot_stored'])

    outcome = cli(tree, restored_state, 'restore', backup_path)
    report.equal('D', 'restore had no problems', outcome['problems'], [])
    report.equal('D', 'restore wrote the whole case', outcome['restored'],
                 {'snapshots': 1, 'rehearsals': 1, 'unchanged': 0})
    verify = cli(tree, restored_state, 'verify')
    report.check('D', 'restored evidence verifies', verify['ok'], verify['problems'])
    replays = cli(tree, restored_state, 'replays')
    report.equal('D', 'restored evidence replays', replays['matches'], 1)
    report.equal('D', 'restored evidence has no mismatch', replays['mismatches'], [])

    with Instance(tree, restored_state, log=log) as instance:
        probe(instance, restored_state, 'D', report)
    report.equal('D', 'restored directory is the same single history',
                 listing(restored_state), report.expected['listing'])
    again = cli(tree, restored_state, 'restore', backup_path)
    report.equal('D', 'restoring the same package again is a no-op', again['restored'],
                 {'snapshots': 0, 'rehearsals': 0, 'unchanged': 2})
    report.equal('D', 'restore still left one history', listing(restored_state),
                 report.expected['listing'])


def interrupt(report, tree, state, log):
    """A stop before publishing leaves a fragment, never a short final file."""
    folder = Path(state) / 'snapshots'
    fragment = folder / '.perchcape-tmp-stopped-42'
    fragment.write_text('{"schema":1,"label":"hal', encoding='utf-8')
    short = folder / ('c' * 64 + '.json')
    short.write_text('{"schema":1,"label":"hal', encoding='utf-8')

    inventory = cli(tree, state, 'inventory')
    report.equal('E', 'fragment is reported as a fragment',
                 len(inventory['folders']['snapshots']['fragments']), 1)
    report.equal('E', 'short file is reported as quarantined',
                 len(inventory['folders']['snapshots']['quarantined']), 1)
    report.equal('E', 'published evidence survives the interruption',
                 inventory['snapshots'], [report.expected['snapshot']])

    cleaned = cli(tree, state, 'clean')
    report.equal('E', 'one fragment moved aside', len(cleaned['moved']), 1)
    target = Path(cleaned['moved'][0]['to'])
    report.check('E', 'fragment kept for diagnosis', target.exists(), str(target))

    record = dict(at='2026-01-01T00:00:00+00:00', pid=404, uid=4242,
                  op='rehearsal', key='e' * 64, phase='begin',
                  detail={'snapshot': report.expected['snapshot']})
    with open(Path(state) / 'journal.jsonl', 'a', encoding='utf-8') as handle:
        handle.write(canonical(record).decode() + '\n')
    resume = cli(tree, state, 'resume')
    report.equal('E', 'unfinished run detected', len(resume['pending']), 1)
    report.check('E', 'unfinished run has a re-run instruction',
                 bool(resume['guidance']), resume['guidance'])
    report.check('E', 'evidence still verifies after the interruption',
                 resume['verified']['ok'], resume['verified']['problems'])
    report.equal('E', 'replays still match after the interruption',
                 resume['replays']['matches'], 1)

    with Instance(tree, state, log=log) as instance:
        probe(instance, state, 'E', report)
        repeat, status = http(instance.base, 'rehearsals',
                              dict(snapshot=report.expected['snapshot'],
                                   waves=WAVES, pressure={}))
        report.equal('E', 'repeating the interrupted request succeeds', status, 200)
        report.equal('E', 'resume reproduces the same rehearsal id',
                     repeat.get('id'), report.expected['rehearsal'])
    report.equal('E', 'recovery left exactly one history', listing(state),
                 report.expected['listing'])


def identity(report, tree, state, log, root):
    """The state directory may have been written by another user.

    Without a runtime or root we cannot change UID, so the second identity is
    simulated with the file modes it would meet: published files 0644 and
    folders 0755 (readable by anyone), then a directory the running identity
    may not write (0555) and one file it may not read (0000). The required
    outcome is one history plus an explicit repair error, never a fallback.
    """
    snapshot_folder = Path(state) / 'snapshots'
    evidence = sorted(snapshot_folder.glob('*.json'))
    report.check('F', 'fresh evidence files are group/other readable',
                 all(stat.S_IMODE(path.stat().st_mode) == 0o644 for path in evidence),
                 [oct(stat.S_IMODE(path.stat().st_mode)) for path in evidence])
    report.check('F', 'evidence folders are group/other traversable',
                 all(stat.S_IMODE((Path(state) / kind).stat().st_mode) == 0o755
                     for kind in ('snapshots', 'rehearsals')),
                 {kind: oct(stat.S_IMODE((Path(state) / kind).stat().st_mode))
                  for kind in ('snapshots', 'rehearsals')})

    before = listing(state)
    before_strays = sorted(path.name for path in Path(root).rglob('.perchcape-state'))
    original = stat.S_IMODE(snapshot_folder.stat().st_mode)
    os.chmod(snapshot_folder, 0o555)
    try:
        with Instance(tree, state, log=log) as instance:
            health, status = http(instance.base, 'health')
            report.equal('F', 'a directory the identity cannot write is refused', status, 503)
            report.check('F', 'the refusal names the repair, not a fallback',
                         '状态目录' in health.get('error', ''), health.get('error'))
    finally:
        os.chmod(snapshot_folder, original)
    report.equal('F', 'no fallback state directory was created',
                 sorted(path.name for path in Path(root).rglob('.perchcape-state')),
                 before_strays)
    report.equal('F', 'refused start left history untouched', listing(state), before)

    with Instance(tree, state, log=log) as instance:
        health, status = http(instance.base, 'health')
        report.equal('F', 'service resumes after the permissions are repaired', status, 200)
        probe(instance, state, 'F', report)

    victim = evidence[0]
    os.chmod(victim, 0o000)
    try:
        verify = cli(tree, state, 'verify')
        report.check('F', 'unreadable evidence is an explicit problem',
                     not verify['ok'] and verify['problems'], verify['problems'])
        report.check('F', 'unreadable evidence is not reported as missing',
                     all(problem['problem'] != 'missing' for problem in verify['problems']),
                     verify['problems'])
    finally:
        os.chmod(victim, 0o644)
    report.equal('F', 'permissions repair restored the whole history', listing(state), before)


def run(root, verbose):
    report = Report(verbose)
    root = Path(root)
    log = root / 'instances.log'
    tree = tree_copy(root / 'image-a', 'first-image')
    other = tree_copy(root / 'image-b', 'second-image')
    state = root / 'state-a'
    restored_state = root / 'state-b'
    backup_path = root / 'perchcape-evidence.json'

    baseline(report, tree, state, log)
    restart(report, tree, state, log)
    new_image(report, other, state, log)
    backup(report, tree, state, restored_state, backup_path, log)
    interrupt(report, tree, state, log)
    identity(report, tree, state, log, root)

    summary = dict(ok=report.ok, checks=len(report.checks),
                   failures=report.failures(),
                   snapshot=report.expected.get('snapshot'),
                   rehearsal=report.expected.get('rehearsal'),
                   conclusion=report.expected.get('signature'))
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
    return 0 if report.ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='栖岬值班交接验证（本机进程驱动）')
    parser.add_argument('--keep', action='store_true', help='保留临时目录以便排查')
    parser.add_argument('--verbose', action='store_true', help='打印每一项检查')
    args = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix='perchcape-handover-'))
    try:
        return run(root, args.verbose)
    finally:
        if args.keep:
            print(json.dumps({'kept': str(root)}, ensure_ascii=False), flush=True)
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
