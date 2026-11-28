from . import RULESET, rehearsal, scenario, snapshot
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

    def _walk_inputs(self, key, plan, pressure):
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        return base, waves, stress, scenario.start(plan.get('start'), base)

    def record(self, key, plan, pressure):
        base, waves, stress, start = self._walk_inputs(key, plan, pressure)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        if start is not None:
            inputs['start'] = start.snapshot()
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress, start))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def step(self, key, plan, pressure):
        """Evaluate a plan without archiving, so callers can inspect a draft first."""
        base, waves, stress, start = self._walk_inputs(key, plan, pressure)
        replay = rehearsal.walk(base, waves, stress, start)
        return {'snapshot': base.id, 'ruleset': RULESET, 'start': start.snapshot() if start is not None else None,
                'steps': replay.steps, 'result': replay.result}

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
        start = scenario.start(inputs.get('start'), snapshot_used)
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'], start)
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def walk(self, key):
        """Re-run a stored plan step by step from its recorded starting point."""
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        start = scenario.start(inputs.get('start'), snapshot_used)
        replay = rehearsal.walk(snapshot_used, inputs['waves'], inputs['pressure'], start)
        return {'id': key, 'matches': replay.result == record['result'],
                'start': start.snapshot() if start is not None else None,
                'steps': replay.steps, 'result': replay.result}
