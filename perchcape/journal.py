"""Append-only operations journal.

The journal is advisory, not authoritative: evidence files are content
addressed and remain valid if the journal is deleted. It exists so an operator
can tell whether the last run before a stop finished publishing, and so that an
interrupted operation can be recognised and repeated.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


LIMIT = 4 * 1024 * 1024


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Journal:
    def __init__(self, directory, limit=LIMIT, file_mode=0o644):
        self.directory = Path(directory)
        self.path = self.directory / 'journal.jsonl'
        self.previous = self.directory / 'journal.1.jsonl'
        self.limit = limit
        self.file_mode = file_mode
        self._warned = False

    def _sync(self):
        try:
            handle = os.open(self.directory, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(handle)
        finally:
            os.close(handle)

    def _rotate(self):
        try:
            if self.path.exists() and self.path.stat().st_size > self.limit:
                os.replace(self.path, self.previous)
        except OSError:
            pass

    def append(self, entry):
        """Best effort. A journal that cannot be written must not lose evidence."""
        record = dict(at=stamp(), pid=os.getpid(), uid=os.getuid(), gid=os.getgid())
        entry = record | dict(entry)
        self._rotate()
        line = json.dumps(entry, ensure_ascii=False, sort_keys=True) + '\n'
        try:
            handle = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, self.file_mode)
            try:
                os.write(handle, line.encode('utf-8'))
                os.fsync(handle)
            finally:
                os.close(handle)
            self._sync()
        except OSError as exc:
            if not self._warned:
                print(f'栖岬 · 操作日志 {self.path} 不可写：{exc}。'
                      '证据仍以内容寻址文件为准。', file=sys.stderr, flush=True)
                self._warned = True

    def begin(self, op, key, detail=None):
        self.append(dict(op=op, key=key, phase='begin', detail=detail))

    def finish(self, op, key, outcome='committed', detail=None):
        self.append(dict(op=op, key=key, phase='end', outcome=outcome, detail=detail))

    def entries(self):
        entries, malformed, unreadable = [], 0, []
        for candidate in (self.previous, self.path):
            try:
                text = candidate.read_text(encoding='utf-8')
            except FileNotFoundError:
                continue
            except (OSError, UnicodeError) as exc:
                unreadable.append(dict(path=str(candidate), problem=str(exc)))
                continue
            for line in text.splitlines():
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except ValueError:
                    malformed += 1
                    continue
                if isinstance(value, dict) and 'op' in value and 'key' in value:
                    entries.append(value)
                else:
                    malformed += 1
        return entries, malformed, unreadable

    def pending(self):
        """Operations that began and never reported an end."""
        entries, _, _ = self.entries()
        opened = {}
        for entry in entries:
            slot = (entry.get('op'), entry.get('key'))
            if entry.get('phase') == 'begin':
                opened[slot] = entry
            elif entry.get('phase') == 'end':
                opened.pop(slot, None)
        return [dict(op=op, key=key, at=value.get('at'), pid=value.get('pid'),
                     uid=value.get('uid'), phase=value.get('phase'), detail=value.get('detail'))
                for (op, key), value in opened.items()]
