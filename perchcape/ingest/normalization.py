"""Snapshot normalization: Schema 1 validation, ordering and reference closure.

This stage owns the canonical shape of a frozen snapshot. It parses each
collection, rejects duplicate identities and UIDs, sorts records by stable key
so list order never influences content identity, and verifies that every pod
reference points at a known node, workload and volume. It deliberately does not
know where the payload came from (source adapters) or how two snapshots relate
(lineage): those responsibilities evolve separately.
"""
from .. import budget_policy, nodes, pods, volumes, workloads
from ..errors import InputError
from ..fields import array, integer, obj, text
from ..identity import scoped

COLLECTIONS = {'nodes': (nodes.read, lambda node: node['name']),
               'workloads': (workloads.read, scoped), 'pods': (pods.read, scoped),
               'volumes': (volumes.read, scoped), 'budgets': (budget_policy.read, scoped)}


class Normalizer:
    """Produce the canonical dictionary backing a Snapshot from Schema 1 data."""

    def __init__(self, collections=None):
        self.collections = collections or COLLECTIONS

    def normalize(self, raw):
        data = obj(raw, '快照')
        normalized = {'schema': integer(data.get('schema'), '快照版本', 1, 1),
                      'label': text(data.get('label'), '快照标记')}
        for kind, (parser, key) in self.collections.items():
            records = [parser(entry) for entry in array(data.get(kind), kind)]
            if len({key(item) for item in records}) != len(records):
                raise InputError(f'{kind} 含重复对象')
            if kind in ('nodes', 'pods') and len({item['uid'] for item in records}) != len(records):
                raise InputError(f'{kind} 含重复 UID')
            normalized[kind] = sorted(records, key=key)
        self.verify_references(normalized)
        return normalized

    def verify_references(self, normalized):
        by = self.index(normalized)
        known_nodes = by['nodes']
        known_volumes = by['volumes']
        known_workloads = by['workloads']
        for pod in normalized['pods']:
            prefix = pod['namespace'] + '/'
            if pod['node'] not in known_nodes:
                raise InputError(f'{scoped(pod)} 引用了未知节点 {pod["node"]}')
            if pod['owner'] and prefix + pod['owner'] not in known_workloads:
                raise InputError(f'{scoped(pod)} 引用了未知工作负载 {pod["owner"]}')
            for name in pod['volumes']:
                if prefix + name not in known_volumes:
                    raise InputError(f'{scoped(pod)} 引用了未知卷 {name}')

    def index(self, normalized):
        return {kind: {key(item): item for item in normalized[kind]}
                for kind, (_, key) in self.collections.items()}


default_normalizer = Normalizer()
