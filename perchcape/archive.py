from . import RULESET, reconcile, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError


class Archive:
    def __init__(self, store):
        self.store = store

    def freeze(self, raw):
        value = snapshot.read(raw)
        self.store.put('snapshots', value.id, value.data)
        return {'id': value.id, **value.data}

    def input(self, key):
        raw = self.store.get('snapshots', key)
        if fingerprint(raw) != key:
            raise IntegrityError('快照内容摘要与引用不同')
        return snapshot.read(raw)

    def record(self, key, plan, pressure):
        base = self.input(key)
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
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}

    # ---- post-maintenance reconciliation -----------------------------------
    def case_tag(self, rehearsal_id):
        return len(self.reconciliation_index(rehearsal_id)) + 1

    def store_reconciliation(self, key, payload):
        self.store.put('reconciliations', key, payload)

    def get_reconciliation(self, key):
        payload = self.store.get('reconciliations', key)
        if fingerprint(payload) != key:
            raise IntegrityError('对账档案摘要与引用不同')
        return {'id': key, **payload}

    def open_reconciliation(self, raw):
        return reconcile.open_case(self, raw)

    def append_reconciliation(self, raw):
        return reconcile.append_case(self, raw)

    def reconciliation_index(self, rehearsal=None):
        cases = {}
        for key in self.store.keys('reconciliations'):
            payload = self.get_reconciliation(key)
            if rehearsal is not None and payload['rehearsal'] != rehearsal:
                continue
            case = payload['case']
            cases.setdefault(case, []).append({'id': key, 'version': payload['version'],
                                               'predecessor': payload['predecessor'],
                                               'rehearsal': payload['rehearsal'],
                                               'status': payload['status'],
                                               'counts': payload['counts'],
                                               'anchor': payload.get('anchor')})
        for versions in cases.values():
            versions.sort(key=lambda row: row['version'])
        return [{'case': case, 'versions': rows} for case, rows in sorted(cases.items())]

    def reconciliation_bundle(self, key):
        record = self.get_reconciliation(key)
        snapshots = {sid: self.input(sid).data for sid in {s['snapshot'] for s in record['samples']}}
        snapshots[record['baseline_snapshot']] = self.input(record['baseline_snapshot']).data
        return dict(evidence=record, rehearsal=self.get(record['rehearsal']), snapshots=snapshots)
