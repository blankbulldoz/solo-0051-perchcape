"""Object identity across snapshots: additions, removals, changes and recreation.

Lineage never decides fingerprints (canonical normalization does) and never
decides whether a payload is acceptable (source adapters and the normalizer
do). Its single question, for a logical key present in both snapshots, is
whether the same object instance changed in place or was recreated under the
same name. Schema 1 answers that with the sampled UID; alternative identity
rules plug in by subclassing LineagePolicy.
"""


class LineagePolicy:
    """Decide whether two same-key records are one instance or a recreation."""

    identity_field = 'uid'

    def is_recreation(self, before, after):
        return before.get(self.identity_field) != after.get(self.identity_field)


default_policy = LineagePolicy()


def diff_collection(old, new, policy=None):
    """Compare two {key: record} indexes and classify every differing key."""
    policy = policy or default_policy
    entries = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if before is None or after is None:
            status = 'added' if before is None else 'removed'
            entries.append(dict(key=key, status=status, before=before, after=after))
            continue
        status = 'replaced' if policy.is_recreation(before, after) else 'changed'
        fields = {k: [before.get(k), after.get(k)] for k in sorted(before.keys() | after.keys())
                  if before.get(k) != after.get(k)}
        entries.append(dict(key=key, status=status, fields=fields))
    return entries
