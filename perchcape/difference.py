from .snapshot import COLLECTIONS


def compare(left, right):
    changes = {}
    for kind in COLLECTIONS:
        old, new = left.by(kind), right.by(kind)
        entries = []
        for key in sorted(old.keys() | new.keys()):
            before, after = old.get(key), new.get(key)
            if before == after:
                continue
            if before is None or after is None:
                status = 'added' if before is None else 'removed'
                entries.append(dict(key=key, status=status, before=before, after=after))
                continue
            status = 'replaced' if before.get('uid') != after.get('uid') else 'changed'
            fields = {k: [before.get(k), after.get(k)] for k in sorted(before.keys() | after.keys())
                      if before.get(k) != after.get(k)}
            entries.append(dict(key=key, status=status, fields=fields))
        changes[kind] = entries
    return {'left': left.id, 'right': right.id, 'changes': changes}
