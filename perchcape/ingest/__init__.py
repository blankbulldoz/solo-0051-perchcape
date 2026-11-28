"""Replaceable intake pipeline: source conversion, normalization, lineage.

The three stages are deliberately independent:

* ``sources`` maps a collection team's shape to the Schema 1 contract and may
  reject a payload with a source-attributed error;
* ``normalization`` validates and canonicalizes Schema 1 data, which alone
  determines the content fingerprint;
* ``lineage`` compares frozen snapshots and distinguishes reordering/equivalent
  representations from same-name objects recreated with a new UID.
"""
from .lineage import LineagePolicy, default_policy, diff_collection
from .normalization import COLLECTIONS, Normalizer, default_normalizer
from .sources import SCHEMA_1, Registry, SourceAdapter, registry

__all__ = ['COLLECTIONS', 'Ingestion', 'LineagePolicy', 'Normalizer', 'Registry',
           'SCHEMA_1', 'SourceAdapter', 'default_normalizer', 'default_policy',
           'diff_collection', 'registry']


class Ingestion:
    """Wire a source registry and a normalizer into one intake boundary."""

    def __init__(self, sources=None, normalizer=None):
        self.sources = sources if sources is not None else registry
        self.normalizer = normalizer if normalizer is not None else default_normalizer

    def to_schema_one(self, raw, source=None):
        """Stage 1: convert a collection payload to a Schema 1 dictionary."""
        return self.sources.resolve(raw, source)

    def normalize(self, raw, source=None):
        """Stage 1 + 2: convert, then validate and canonicalize the payload."""
        return self.normalizer.normalize(self.to_schema_one(raw, source))


default_ingestion = Ingestion()
