"""Source adapters: convert collection-team payloads into the Schema 1 shape.

A source adapter is the only boundary that understands how one collection team
serializes a snapshot. Its sole job is to turn that team's payload into a plain
Schema 1 dictionary; validation, normalization, fingerprinting and identity
comparison happen in later, independently evolvable stages.

Adapters register by name so a second collection team can plug in without
touching normalization or lineage code. The default adapter is the identity
adapter, preserving the historical Schema 1 intake.
"""
from ..errors import SourceRejected
from ..fields import obj

SCHEMA_1 = 'perchcape-schema-1'


class SourceAdapter:
    """Convert one collection shape into a Schema 1 snapshot dictionary."""

    name = SCHEMA_1

    def convert(self, raw):
        """Return the Schema 1 payload, or raise SourceRejected.

        The default implementation performs only the shape-level check that the
        rest of the pipeline used to assume itself: the payload is an object.
        Semantic validation belongs to the normalization stage.
        """
        if not isinstance(raw, dict):
            raise SourceRejected('快照 必须是对象', self.name)
        return raw


class SchemaOneAdapter(SourceAdapter):
    """Identity adapter for the native 栖岬 Schema 1 contract."""


class Registry:
    """Map source names to adapters; the replaceable intake seam."""

    def __init__(self):
        self._adapters = {}
        self.register(SchemaOneAdapter())

    def register(self, adapter):
        if not isinstance(adapter, SourceAdapter):
            raise TypeError('来源适配器必须继承 SourceAdapter')
        if not adapter.name or not isinstance(adapter.name, str):
            raise ValueError('来源适配器必须声明名称')
        self._adapters[adapter.name] = adapter
        return adapter

    def get(self, name):
        try:
            return self._adapters[name]
        except KeyError:
            raise SourceRejected(f'未知采集来源 {name}', name) from None

    def names(self):
        return sorted(self._adapters)

    def resolve(self, raw, source=None):
        """Pick an adapter (explicit name or payload hint) and convert raw."""
        data = obj(raw, '快照')
        name = source if source is not None else data.get('source', SCHEMA_1)
        if not isinstance(name, str) or not name:
            raise SourceRejected('采集来源标识必须是非空字符串', str(name))
        return self.get(name).convert(data)


registry = Registry()
