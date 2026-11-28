"""Reference adapters for collection teams whose shape is not native Schema 1.

Each adapter is a self-contained example of the replaceable intake seam:
register it with :data:`perchcape.ingest.registry` (or inject it into an
:class:`~perchcape.ingest.Ingestion`) and snapshots from that collection team
flow through the unchanged normalization and lineage stages.

Call :func:`install` to register every bundled reference adapter.
"""
from ..sources import registry
from .team_b import TEAM_B, TeamBAdapter

__all__ = ['TEAM_B', 'TeamBAdapter', 'install']


def install(target=None):
    target = target if target is not None else registry
    target.register(TeamBAdapter())
    return target
