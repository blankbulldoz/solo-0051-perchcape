"""Turn a maintenance ticket into a wave plan that fits the maintenance window.

The search is a depth-first branch and bound over the ticket's units: each
required batch stays one wave, each optional candidate is one node, and a wave
may wait for any replacement that is about to become ready.  Only readiness
events change feasibility, so waits at other offsets are dominated and skipped.

The search reports how it ended instead of guessing: ``solved`` and
``infeasible`` are exhaustive conclusions, ``partial`` and ``unknown`` mean the
step or time limit was reached (with and without a usable plan respectively).
"""
import time
from collections import Counter
from copy import copy
from dataclasses import replace

from . import rehearsal, scenario
from .errors import InputError
from .state import State
from .wave import rehearse

STEP_CLOCK = 64


class BudgetExceeded(Exception):
    def __init__(self, hit):
        super().__init__(hit)
        self.hit = hit


def clone(state):
    return replace(state, replicas=copy(state.replicas), offline=set(state.offline),
                   drained=set(state.drained))


def settle_minute(state):
    """The minute the last replacement is ready; the window is held until then."""
    return max([state.minute] + [replica.ready_at for replica in state.replicas.values()
                                 if replica.node not in state.offline and replica.ready_at is not None])


def waits(state, deadline):
    """Only waits that reach a pending readiness change can help a later wave."""
    room = deadline - state.minute
    if room < 0:
        return []
    events = {replica.ready_at - state.minute for replica in state.replicas.values()
              if replica.ready_at is not None and replica.node not in state.offline
              and state.minute < replica.ready_at <= deadline}
    return [0] + sorted(delta for delta in events if 0 < delta <= room)


def units(ticket):
    """Split the ticket into units; the locked first wave is taken out of them."""
    locked = set(ticket['first']['nodes']) if ticket['first'] else set()
    covered = {node for batch in ticket['batches'] for node in batch['nodes']}
    covered |= set(ticket['optional']['candidates'])
    stray = locked - covered
    if stray:
        raise InputError(f'锁定首波包含工单外节点 {", ".join(sorted(stray))}')
    locked_optional = [node for node in ticket['optional']['candidates'] if node in locked]
    if len(locked_optional) > ticket['optional']['count']:
        raise InputError('锁定首波中的可选节点超过可选目标数量')
    required = []
    for index, batch in enumerate(ticket['batches'], start=1):
        inside = set(batch['nodes']) & locked
        if inside and inside != set(batch['nodes']):
            raise InputError(f'锁定首波只包含批次 {index} 的部分节点')
        if not inside:
            required.append(dict(kind='required', key=f'batch:{index}', label=f'批次 {index}',
                                 node=None, nodes=batch['nodes']))
    optional = [dict(kind='optional', key=f'optional:{node}', label=node, node=node, nodes=[node])
                for node in ticket['optional']['candidates'] if node not in locked]
    return required, optional, locked_optional


class Search:
    def __init__(self, snapshot, ticket, stress, limits):
        self.snapshot = snapshot
        self.ticket = ticket
        self.stress = stress
        self.reserves = scenario.reservations(stress)
        self.deadline = ticket['deadline']
        self.limits = limits
        self.required, self.optional, self.locked_optional = units(ticket)
        self.all_required = {unit['key'] for unit in self.required}
        self.count = ticket['optional']['count']
        self.start = time.monotonic()
        self.steps = 0
        self.seen = {}
        self.failures = {unit['key']: Counter() for unit in self.required + self.optional}
        self.viable = set()
        self.best = None
        self.hit = None

    def elapsed_ms(self):
        return int((time.monotonic() - self.start) * 1000)

    def tick(self):
        self.steps += 1
        if self.steps >= self.limits['steps']:
            raise BudgetExceeded('steps')
        if self.steps % STEP_CLOCK == 0 and self.elapsed_ms() >= self.limits['ms']:
            raise BudgetExceeded('time')

    def note(self, unit, blocker, settle=None):
        code = blocker['code'] if blocker else 'completed'
        if settle is not None and settle > self.deadline:
            code = 'deadline'
        self.failures[unit['key']][code] += 1

    def initial(self):
        state = State.from_snapshot(self.snapshot, self.stress['offline'])
        waves = []
        chosen = set(self.locked_optional)
        if self.ticket['first'] is None:
            return state, set(), chosen, waves, None
        lock = self.ticket['first']
        candidate, facts = rehearse(self.snapshot, clone(state), lock, self.reserves)
        if facts['status'] != 'completed':
            return None, set(), chosen, [], dict(
                code='locked_first_wave', blocker=facts['blocker'])
        settled = settle_minute(candidate)
        if settled > self.deadline:
            return None, set(), chosen, [], dict(
                code='locked_first_wave', blocker=dict(code='deadline', minute=settled))
        waves.append(dict(nodes=lock['nodes'], wait=lock['wait'], kind='lock', label='锁定首波'))
        return candidate, set(), chosen, waves, None

    def run(self):
        state, done, chosen, waves, lock_error = self.initial()
        if state is None:
            return self.finish(lock_error)
        try:
            self.visit(state, done, chosen, waves)
        except BudgetExceeded as exc:
            self.hit = exc.hit
        return self.finish(lock_error)

    def signature(self, state, done, chosen):
        return (frozenset(done), frozenset(chosen), state.minute, frozenset(state.drained),
                tuple(sorted((key, replica.node, replica.ready_at, replica.generation)
                             for key, replica in state.replicas.items())))

    def ordered(self, pending, state):
        """Most constrained batches first, optional nodes last."""
        def rank(unit):
            moving = sum(1 for replica in state.replicas.values() if replica.node in unit['nodes'])
            return (unit['kind'] == 'optional', -moving, unit['key'])
        return sorted(pending, key=rank)

    def visit(self, state, done, chosen, waves):
        self.tick()
        if done == self.all_required:
            self.consider(state, chosen, waves)
        pending = [unit for unit in self.required if unit['key'] not in done]
        if len(chosen) < self.count:
            pending += [unit for unit in self.optional if unit['node'] not in chosen]
        if self.bound(state, chosen, pending):
            return
        key = self.signature(state, done, chosen)
        previous = self.seen.get(key)
        if previous is not None and previous <= len(waves):
            return
        self.seen[key] = len(waves)
        for unit in self.ordered(pending, state):
            for delay in waits(state, self.deadline):
                self.tick()
                candidate, facts = rehearse(self.snapshot, clone(state),
                                            dict(nodes=unit['nodes'], wait=delay), self.reserves)
                if facts['status'] != 'completed':
                    self.note(unit, facts.get('blocker'))
                    continue
                settled = settle_minute(candidate)
                self.note(unit, None, settled)
                if settled > self.deadline:
                    continue
                next_done = set(done)
                next_chosen = set(chosen)
                if unit['kind'] == 'required':
                    next_done.add(unit['key'])
                else:
                    next_chosen.add(unit['node'])
                self.visit(candidate, next_done, next_chosen,
                           waves + [dict(nodes=unit['nodes'], wait=delay, kind=unit['kind'],
                                         label=unit['label'])])

    def bound(self, state, chosen, pending):
        """Settle can never drop below the current minute, so below-best is safe to cut."""
        if self.best is None:
            return False
        remaining = sum(1 for unit in pending if unit['kind'] == 'optional')
        ceiling = min(self.count, len(chosen) + remaining)
        if ceiling < self.best['count']:
            return True
        return ceiling == self.best['count'] and state.minute >= self.best['settle']

    def consider(self, state, chosen, waves):
        if self.hit is not None:
            return
        settled = settle_minute(state)
        if settled > self.deadline:
            return
        self.viable.update(chosen)
        value = (-len(chosen), settled)
        if self.best is None or value < self.best['value']:
            self.best = dict(value=value, count=len(chosen), settle=settled,
                             waves=[dict(wave) for wave in waves])

    def finish(self, lock_error):
        if self.best is not None:
            self.best['waves'] = self.compact(self.best['waves'])
        plan = self.describe(self.best) if self.best is not None else None
        if plan is None and self.hit is not None:
            status = 'unknown'
        elif plan is None:
            status = 'infeasible'
        elif self.hit is not None:
            status = 'partial'
        else:
            status = 'solved'
        return dict(status=status, feasible=plan is not None, deadline=self.deadline,
                    plan=plan, search=dict(limits=self.limits, steps=self.steps,
                                           elapsed_ms=self.elapsed_ms(),
                                           exhausted=self.hit is None,
                                           complete=self.complete(plan),
                                           hit=self.hit),
                    diagnosis=self.diagnose(status, lock_error, plan))

    def complete(self, plan):
        """Whether the returned plan already meets every goal it was asked for.

        A limit-trimmed search may stop with a valid plan that still misses some
        optional targets.  That case is reported as an incomplete, usable plan
        instead of being presented as the best one available.
        """
        return plan is not None and plan['optional']['met']

    def describe(self, best):
        result = rehearsal.simulate(self.snapshot, best['waves'], self.stress)
        settled = max([result['end_minute']] + [event['minute'] for event in result['pending']])
        drained = set(result['drained'])
        batches = [dict(batch=index, nodes=batch['nodes'],
                        completed=all(node in drained for node in batch['nodes']))
                   for index, batch in enumerate(self.ticket['batches'], start=1)]
        selected = [node for node in self.ticket['optional']['candidates'] if node in drained]
        return dict(waves=[dict(nodes=wave['nodes'], wait=wave['wait']) for wave in best['waves']],
                    kinds=[wave['kind'] for wave in best['waves']],
                    result=result, settle_minute=settled, margin=self.deadline - settled,
                    required=dict(batches=batches, completed=sum(row['completed'] for row in batches),
                                  total=len(batches),
                                  missing=sorted({node for batch in self.ticket['batches']
                                                  for node in batch['nodes']} - drained)),
                    optional=dict(requested=self.count, selected=selected,
                                  completed=len(selected), met=len(selected) >= self.count,
                                  detail=self.detail(selected)),
                    window=dict(start_minute=0, finish_minute=settled, deadline=self.deadline,
                                margin=self.deadline - settled))

    def state_after(self, waves):
        state = State.from_snapshot(self.snapshot, self.stress['offline'])
        for wave in waves:
            state, facts = rehearse(self.snapshot, clone(state),
                                    dict(nodes=wave['nodes'], wait=wave['wait']), self.reserves)
            if facts['status'] != 'completed':
                return None
        return state

    def detail(self, selected):
        """Why each candidate is or is not on the returned plan."""
        met = len(selected) >= self.count
        state = self.state_after(self.best['waves'])
        rows = []
        for node in self.ticket['optional']['candidates']:
            if node in selected:
                rows.append(dict(node=node, status='selected'))
                continue
            codes = self.try_node(state, node)
            row = dict(node=node, status='not_needed' if met and not codes else 'blocked',
                       blockers=codes)
            if not codes:
                row['status'] = 'not_needed' if met else 'possible'
            elif self.blocks_required(node):
                # The decisive case: this candidate is cheap on its own but would
                # take away the last placement a required batch still needs.
                row['status'] = 'conflicts_required'
            elif node in self.viable:
                row['status'] = 'swapped'
                row['detail'] = '其他可行排法可完成此节点，本方案未选'
            rows.append(row)
        return rows

    def blocks_required(self, node):
        """Check the candidate actually leaves a required batch unplaceable.

        The probe runs with every required batch still outstanding, so a
        blocker attributed to a required node is caused by this candidate
        taking its last compatible spot.
        """
        snapshot = self.snapshot
        state = State.from_snapshot(snapshot, self.stress['offline'])
        if self.ticket['first'] is not None:
            state, facts = rehearse(snapshot, clone(state), self.ticket['first'], self.reserves)
            if facts['status'] != 'completed':
                return False
        probe, facts = rehearse(snapshot, clone(state),
                                dict(nodes=[node], wait=0), self.reserves)
        if facts['status'] != 'completed' or settle_minute(probe) > self.deadline:
            return False
        for unit in self.required:
            for delay in waits(probe, self.deadline):
                _, after = rehearse(snapshot, clone(probe),
                                    dict(nodes=unit['nodes'], wait=delay), self.reserves)
                if after['status'] == 'completed':
                    break
            else:
                return True
        return False

    def try_node(self, state, node):
        if state is None:
            return ['after_blocked_wave']
        codes = set()
        for delay in waits(state, self.deadline):
            candidate, facts = rehearse(self.snapshot, clone(state),
                                        dict(nodes=[node], wait=delay), self.reserves)
            if facts['status'] != 'completed':
                codes.add(facts['blocker']['code'])
            elif settle_minute(candidate) <= self.deadline:
                return []
            else:
                codes.add('deadline')
        return sorted(codes)

    def compact(self, waves):
        """Merge back-to-back optional waves that need no extra wait between them."""
        while True:
            merged = None
            for index in range(len(waves) - 1):
                left, right = waves[index], waves[index + 1]
                if left['kind'] == 'optional' and right['kind'] == 'optional' \
                        and right['wait'] == 0:
                    merged = (waves[:index]
                              + [dict(nodes=sorted(set(left['nodes'] + right['nodes'])),
                                      wait=left['wait'], kind='optional', label='可选批次')]
                              + waves[index + 2:])
                    break
            if merged is None:
                return waves
            trial = [dict(nodes=wave['nodes'], wait=wave['wait']) for wave in merged]
            result = rehearsal.simulate(self.snapshot, trial, self.stress)
            settled = max([result['end_minute']] + [event['minute'] for event in result['pending']])
            if result['status'] != 'completed' or settled > self.best['settle']:
                return waves
            waves = merged

    def diagnose(self, status, lock_error, plan):
        notes = []
        if lock_error is not None:
            notes.append(lock_error)
        if status in ('partial', 'unknown'):
            notes.append(dict(code='search_limit', hit=self.hit,
                              detail='达到求解上限而提前停止，结论不完整'))
        if plan is None and status == 'infeasible':
            for unit in self.required:
                codes = sorted(code for code in self.failures[unit['key']] if code != 'completed')
                if codes:
                    notes.append(dict(code='required_unreachable', batch=unit['key'][6:],
                                      nodes=unit['nodes'], blockers=codes))
            explored = any(self.failures[unit['key']] for unit in self.required)
            if lock_error is None or explored:
                notes.append(dict(code='no_plan',
                                  detail='搜索空间内没有满足必撤批次与最晚收尾的波次'))
        return notes


def solve(snapshot, ticket, stress, limits):
    return Search(snapshot, ticket, stress, limits).run()
