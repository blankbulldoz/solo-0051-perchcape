from dataclasses import dataclass

from . import budget_policy, migration, nodes, pods, schema2, volumes, workloads
from .canonical import fingerprint
from .errors import InputError
from .fields import array, integer, obj, text
from .identity import scoped

V1_READERS = {'nodes': nodes.read, 'workloads': workloads.read, 'pods': pods.read,
              'volumes': volumes.read, 'budgets': budget_policy.read}
V2_READERS = {**V1_READERS, 'nodes': schema2.read_node, 'pods': schema2.read_pod}


@dataclass(frozen=True)
class Snapshot:
    data: dict

    @property
    def id(self):
        return fingerprint(self.data)

    def by(self, kind):
        key = COLLECTIONS[kind]
        return {key(item): item for item in self.data[kind]}


COLLECTIONS = {'nodes': lambda node: node['name'],
               'workloads': scoped, 'pods': scoped,
               'volumes': scoped, 'budgets': scoped}


def read(raw):
    data = obj(raw, '快照')
    version = integer(data.get('schema'), '快照版本', 1, 2)
    readers = V2_READERS if version == 2 else V1_READERS
    normalized = {'schema': version,
                  'label': text(data.get('label'), '快照标记')}
    if version == 2:
        provenance = migration.validate_provenance(data)
        if provenance is not None:
            normalized['provenance'] = provenance
    for kind, key in COLLECTIONS.items():
        parser = readers[kind]
        records = [parser(entry) for entry in array(data.get(kind), kind)]
        if len({key(item) for item in records}) != len(records):
            raise InputError(f'{kind} 含重复对象')
        if kind in ('nodes', 'pods') and len({item['uid'] for item in records}) != len(records):
            raise InputError(f'{kind} 含重复 UID')
        normalized[kind] = sorted(records, key=key)
    snapshot = Snapshot(normalized)
    verify_references(snapshot)
    return snapshot


def verify_references(snapshot):
    known_nodes = snapshot.by('nodes')
    known_volumes = snapshot.by('volumes')
    known_workloads = snapshot.by('workloads')
    for pod in snapshot.data['pods']:
        prefix = pod['namespace'] + '/'
        if pod['node'] not in known_nodes:
            raise InputError(f'{scoped(pod)} 引用了未知节点 {pod["node"]}')
        if pod['owner'] and prefix + pod['owner'] not in known_workloads:
            raise InputError(f'{scoped(pod)} 引用了未知工作负载 {pod["owner"]}')
        for name in pod['volumes']:
            if prefix + name not in known_volumes:
                raise InputError(f'{scoped(pod)} 引用了未知卷 {name}')
