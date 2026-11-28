from . import RULESET, rehearsal, recovery, scenario, snapshot
from .canonical import fingerprint
from .errors import InputError, IntegrityError
from .rehearsal import execute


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

    def recover(self, key, plan):
        """Rehearse a partial reverse from the completed waves of one archived rehearsal."""
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        if not any(wave['status'] == 'completed' for wave in record['result']['waves']):
            raise InputError('该预演没有已完成的波次，没有可恢复的副本')
        snapshot_used = self.input(inputs['snapshot'])
        state, source = execute(snapshot_used, inputs['waves'], inputs['pressure'])
        request = recovery.read(plan)
        result = recovery.simulate(snapshot_used, state, source,
                                   scenario.reservations(inputs['pressure']), request)
        payload = dict(source=key, inputs=request, result=result)
        identity = fingerprint(payload)
        self.store.put('recoveries', identity, payload)
        return {'id': identity, **payload}

    def load_recovery(self, key):
        payload = self.store.get('recoveries', key)
        if fingerprint(payload) != key:
            raise IntegrityError('恢复预演档案摘要与引用不同')
        return {'id': key, **payload}

    def replay_recovery(self, key):
        payload = self.load_recovery(key)
        result = self.recover(payload['source'], payload['inputs'])
        return {'id': key, 'matches': result['id'] == key and result['result'] == payload['result'],
                'result': result['result']}
