"""Snapshot comparison (compatibility facade over ingest.lineage)."""
from .ingest import COLLECTIONS, default_policy
from .ingest.lineage import diff_collection

__all__ = ['compare']


def compare(left, right, policy=None):
    policy = policy or default_policy
    changes = {}
    for kind in COLLECTIONS:
        changes[kind] = diff_collection(left.by(kind), right.by(kind), policy)
    return {'left': left.id, 'right': right.id, 'changes': changes}
