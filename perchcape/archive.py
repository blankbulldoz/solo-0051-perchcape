from . import RULESET, rehearsal, scenario, snapshot, solver, ticket as tickets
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

    def solve(self, key, plan, pressure):
        base = self.input(key)
        order = tickets.read(plan.get('ticket'), base)
        stress = scenario.pressure(pressure, base)
        limits = tickets.limits(plan.get('limits'))
        outcome = solver.solve(base, order, stress, limits)
        inputs = dict(snapshot=base.id, ticket=order, pressure=stress, limits=limits,
                      ruleset=RULESET)
        payload = dict(inputs=inputs, result=evidence(outcome))
        identity = fingerprint(payload)
        self.store.put('solves', identity, payload)
        measurement = dict(steps=outcome['search']['steps'],
                           elapsed_ms=outcome['search']['elapsed_ms'])
        return {'id': identity, **payload, 'telemetry': measurement}

    def get_solve(self, key):
        payload = self.store.get('solves', key)
        if fingerprint(payload) != key:
            raise IntegrityError('工单预演档案摘要与引用不同')
        return {'id': key, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if fingerprint(payload) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key):
        record = self.get(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def bundle_solve(self, key):
        record = self.get_solve(key)
        return dict(evidence=record, snapshot=self.input(record['inputs']['snapshot']).data)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}

    def replay_solve(self, key):
        record = self.get_solve(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = solver.solve(snapshot_used, inputs['ticket'], inputs['pressure'],
                              inputs['limits'])
        return {'id': key, 'matches': evidence(result) == record['result'],
                'archived_exhausted': record['result']['search']['exhausted'],
                'replay_exhausted': result['search']['exhausted'], 'result': result}


def evidence(outcome):
    """How much wall-clock or how many steps a search needed is measurement, not
    evidence: a time-limited run stops on a different step each time.  Keeping
    those out lets the same ticket and limits keep one stable identity."""
    result = {key: value for key, value in outcome.items() if key != 'search'}
    result['search'] = {key: value for key, value in outcome['search'].items()
                        if key not in ('elapsed_ms', 'steps')}
    return result
