from . import RULESET, rehearsal, runbook, scenario, snapshot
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

    def derive(self, key):
        """Freeze a passed rehearsal into an execution sheet, reusing any existing one."""
        record = self.get(key)
        value = runbook.build(record, self.input(record['inputs']['snapshot']))
        identity = runbook.identity(value)
        self.store.put('runbooks', identity, value)
        return {'id': identity, **value}

    def runbook(self, key):
        record = self.store.get('runbooks', key)
        if runbook.identity(record) != key:
            raise IntegrityError('执行单摘要与引用不同')
        return {'id': key, **record}

    def worksheet(self, key):
        record = self.runbook(key)
        return {'runbook': record, 'sheet': runbook.sheet(record), 'view': self.view(key)}

    def sheet(self, key):
        return runbook.sheet(self.runbook(key))

    def backfill(self, key, raw):
        record = self.runbook(key)
        value = runbook.read_backfill(raw, record)
        identity = fingerprint(value)
        self.store.put('backfills', identity, value)
        return {'id': identity, 'backfill': {'id': identity, **value}, 'view': self.view(key)}

    def _backfills(self, key):
        rows = []
        for identity in self.store.keys('backfills'):
            raw = self.store.get('backfills', identity)
            if fingerprint(raw) != identity:
                raise IntegrityError(f'回填 {identity} 内容摘要与引用不同')
            if raw.get('runbook') == key:
                rows.append({'id': identity, **raw})
        return rows

    def backfills(self, key):
        self.runbook(key)
        return self._backfills(key)

    def view(self, key):
        record = self.runbook(key)
        return runbook.view(record, self._backfills(key))

    def runbook_bundle(self, key):
        record = self.runbook(key)
        page = self.view(key)
        return dict(evidence=record, snapshot=self.input(record['snapshot']).data,
                    sheet=runbook.sheet(record), view=page, backfills=page['backfills'])
