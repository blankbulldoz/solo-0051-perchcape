"""Schema 1 snapshot intake (compatibility facade).

The historical single-function boundary now delegates to the three separately
evolvable stages in :mod:`perchcape.ingest`: source conversion lives in
``ingest.sources``, canonicalization (including the fingerprint contract) in
``ingest.normalization`` and cross-snapshot identity in ``ingest.lineage``.
The names and messages exported here remain unchanged for existing callers and
archived Schema 1 evidence.
"""
from dataclasses import dataclass

from .canonical import fingerprint
from .ingest import COLLECTIONS, default_ingestion
from .ingest.normalization import default_normalizer

__all__ = ['COLLECTIONS', 'Snapshot', 'read', 'verify_references']


@dataclass(frozen=True)
class Snapshot:
    data: dict

    @property
    def id(self):
        return fingerprint(self.data)

    def by(self, kind):
        _, key = COLLECTIONS[kind]
        return {key(item): item for item in self.data[kind]}


def read(raw):
    return Snapshot(default_ingestion.normalize(raw))


def verify_references(snapshot):
    default_normalizer.verify_references(snapshot.data)
