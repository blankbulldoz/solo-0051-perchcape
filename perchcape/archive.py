from . import RULESET, migration, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import InputError, IntegrityError


class Archive:
    def __init__(self, store):
        self.store = store

    def freeze(self, raw):
        value = snapshot.read(raw)
        self.store.put('snapshots', value.id, value.data)
        return {'id': value.id, **value.data,
                'collection_required': migration.collection_required(value.data)}

    def input(self, key):
        raw = self.store.get('snapshots', key)
        if fingerprint(raw) != key:
            raise IntegrityError('快照内容摘要与引用不同')
        return snapshot.read(raw)

    def upgrade(self, key):
        """升级已归档的 Schema 1 快照；老证据原样保留，返回新 Schema 2 快照。"""
        source = self.input(key)
        if source.data['schema'] != 1:
            raise InputError('升级操作只接受 Schema 1 快照')
        upgraded = migration.upgrade(source.data)
        return self.freeze(upgraded)

    def supplement(self, key, attestations):
        """对须补采的 Schema 2 快照补录卷绑定，生成可复算的新快照。"""
        source = self.input(key)
        if source.data['schema'] != 2:
            raise InputError('补采操作只接受 Schema 2 快照')
        completed = migration.supplement(source.data, attestations)
        return self.freeze(completed)

    def lineage(self, key):
        snapshot = self.input(key)
        provenance = snapshot.data.get('provenance')
        chain = []
        origin = key
        if provenance is not None:
            origin = provenance['origin_snapshot']
            chain.append({'snapshot': provenance['source_snapshot'],
                          'schema': provenance['source_schema'],
                          'operation': provenance['operation'],
                          'migration': provenance['migration'],
                          'units': provenance['units']})
        return {'id': key, 'schema': snapshot.data['schema'], 'origin_snapshot': origin,
                'collection_required': migration.collection_required(snapshot.data),
                'provenance': provenance, 'ancestors': chain}

    def record(self, key, plan, pressure):
        base = self.input(key)
        missing = migration.collection_required(base.data)
        if missing:
            raise InputError('快照仍有 Pod 未取得卷绑定信息，须先补采后再预演：'
                             + '、'.join(missing))
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if fingerprint(payload) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key):
        record = self.get(key)
        snapshot_key = record['inputs']['snapshot']
        return dict(evidence=record, snapshot=self.input(snapshot_key).data,
                    lineage=self.lineage(snapshot_key))

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        # 档案只按摘要绑定输入；摘要不同即不同快照，绝不静默切到新 UID 的对象。
        if snapshot_used.id != inputs['snapshot']:
            raise IntegrityError('复算输入与档案引用的快照不同')
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'schema': snapshot_used.data['schema'],
                'matches': result == record['result'], 'result': result}
