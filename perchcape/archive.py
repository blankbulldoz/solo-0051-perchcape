from . import RULESET, continuation, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError, InputError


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
        evidence = dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)
        link = record['inputs'].get('continuation')
        if link:
            previous = self.get(link['record'])
            evidence['continuation'] = dict(record=previous['id'], inputs=previous['inputs'],
                                            snapshot=self.input(link['snapshot']).data)
        return evidence

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        if inputs.get('continuation'):
            result = self._rebuild(record)
        else:
            result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def _rebuild(self, record):
        """Recompute a continuation from its two frozen inputs alone."""
        link = record['inputs']['continuation']
        previous = self.get(link['record'])
        prior = self.input(previous['inputs']['snapshot'])
        base = self.input(record['inputs']['snapshot'])
        ledger = continuation.analyze(previous, prior, base)
        decisions = continuation.read_decisions(link['decisions'], ledger['rejected'])
        stress = scenario.pressure(record['inputs']['pressure'], base)
        return continuation.derive(previous, prior, base, ledger, decisions, stress)

    def continue_(self, key, previous_key, request):
        previous = self.get(previous_key)
        if previous['inputs']['ruleset'] != RULESET:
            raise IntegrityError('旧预演使用了不同的规则版本')
        base = self.input(key)
        prior = self.input(previous['inputs']['snapshot'])
        if prior.id == base.id:
            raise InputError('续跑需要一份与旧预演不同的快照')
        ledger = continuation.analyze(previous, prior, base)
        decisions = continuation.read_decisions(request.get('decisions'), ledger['rejected'])
        stress = scenario.pressure(request.get('pressure', {}), base)
        result = continuation.derive(previous, prior, base, ledger, decisions, stress)
        if result['status'] == 'needs_decision':
            return dict(id=None, previous=previous_key, **result)
        inputs = dict(snapshot=base.id, waves=previous['inputs']['waves'], pressure=stress,
                      ruleset=RULESET,
                      continuation=dict(record=previous_key, snapshot=prior.id, decisions=decisions))
        payload = dict(inputs=inputs, result=result)
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}
