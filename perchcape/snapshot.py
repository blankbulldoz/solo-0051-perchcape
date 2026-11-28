from dataclasses import dataclass

from . import budget_policy, nodes, pods, volumes, workloads
from .canonical import fingerprint
from .errors import InputError
from .fields import array, integer, obj, text
from .identity import scoped


COLLECTIONS = {'nodes': (nodes.read, lambda node: node['name']),
               'workloads': (workloads.read, scoped), 'pods': (pods.read, scoped),
               'volumes': (volumes.read, scoped), 'budgets': (budget_policy.read, scoped)}
KINDS = tuple(COLLECTIONS)


def object_key(kind, item):
    return COLLECTIONS[kind][1](item)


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
    data = obj(raw, '快照')
    return assemble(data, allow_dangling=False)


def assemble(data, allow_dangling):
    """Normalize a complete snapshot, or a partial overlay that may leave dangling references."""
    normalized = {'schema': integer(data.get('schema'), '快照版本', 1, 1),
                  'label': text(data.get('label'), '快照标记')}
    for kind, (parser, key) in COLLECTIONS.items():
        records = [parser(entry) for entry in array(data.get(kind), kind)]
        if len({key(item) for item in records}) != len(records):
            raise InputError(f'{kind} 含重复对象')
        if kind in ('nodes', 'pods') and len({item['uid'] for item in records}) != len(records):
            raise InputError(f'{kind} 含重复 UID')
        normalized[kind] = sorted(records, key=key)
    snapshot = Snapshot(normalized)
    if not allow_dangling:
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


def dangling(snapshot):
    """Report every pod reference that the frozen snapshot does not close."""
    known_nodes = snapshot.by('nodes')
    known_volumes = snapshot.by('volumes')
    known_workloads = snapshot.by('workloads')
    rows = []
    for pod in snapshot.data['pods']:
        key = scoped(pod)
        prefix = pod['namespace'] + '/'
        if pod['node'] not in known_nodes:
            rows.append(dict(key=key, field='node', missing=pod['node']))
        if pod['owner'] and prefix + pod['owner'] not in known_workloads:
            rows.append(dict(key=key, field='owner', missing=pod['owner']))
        for name in pod['volumes']:
            if prefix + name not in known_volumes:
                rows.append(dict(key=key, field='volume', missing=name))
    return sorted(rows, key=lambda row: (row['key'], row['field'], row['missing']))


def apply_overlay(base, overlay):
    """Return a new, fully closed snapshot with the overlay's objects applied to the base.

    Withdrawals may target any member, but one that leaves a pod reference dangling rejects
    the whole correction. Assertions may add or replace a member and may repair references.
    """
    merged = {kind: list(base.data[kind]) for kind in KINDS}
    for kind in KINDS:
        index = {object_key(kind, item): item for item in merged[kind]}
        for key in overlay['withdraw'][kind]:
            index.pop(key, None)
        index.update({object_key(kind, item): item for item in overlay['assert_'][kind]})
        merged[kind] = sorted(index.values(), key=lambda item: object_key(kind, item))
    candidate = Snapshot({'schema': base.data['schema'], 'label': base.data['label'], **merged})
    broken = dangling(candidate)
    if broken:
        raise InputError('更正会使 Pod 引用悬空：' + '、'.join(
            f'{row["key"]} 的{row["field"]} {row["missing"]}' for row in broken))
    return candidate

