from dataclasses import dataclass

from . import budget_policy, nodes, pods, storage, volumes, workloads
from .canonical import fingerprint
from .errors import InputError
from .fields import array, integer, obj, text
from .identity import scoped


COLLECTIONS = {'nodes': (nodes.read, lambda node: node['name']),
               'workloads': (workloads.read, scoped), 'pods': (pods.read, scoped),
               'volumes': (volumes.read, scoped), 'budgets': (budget_policy.read, scoped)}


@dataclass(frozen=True)
class Snapshot:
    data: dict

    @property
    def id(self):
        return fingerprint(self.data)

    def by(self, kind):
        _, key = COLLECTIONS[kind]
        return {key(item): item for item in self.data[kind]}

    @property
    def storage(self):
        return self.data.get('storage', {'drivers': {}, 'zone_detach_limits': {}})


def read(raw):
    data = obj(raw, '快照')
    normalized = {'schema': integer(data.get('schema'), '快照版本', 1, 1),
                  'label': text(data.get('label'), '快照标记')}
    for kind, (parser, key) in COLLECTIONS.items():
        records = [parser(entry) for entry in array(data.get(kind), kind)]
        if len({key(item) for item in records}) != len(records):
            raise InputError(f'{kind} 含重复对象')
        if kind in ('nodes', 'pods') and len({item['uid'] for item in records}) != len(records):
            raise InputError(f'{kind} 含重复 UID')
        normalized[kind] = sorted(records, key=key)
    storage_normalized = storage.read(data.get('storage'))
    if storage.is_active(storage_normalized):
        normalized['storage'] = storage_normalized
    snapshot = Snapshot(normalized)
    verify_references(snapshot)
    if 'storage' in normalized:
        storage.validate(snapshot, storage.policy(normalized['storage']))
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
