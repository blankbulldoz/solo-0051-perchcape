"""Retry planning for a blocked rehearsal wave.

The advisor keeps every completed wave and the relative order of later waves
untouched. Only the first blocked wave is reorganised: its target nodes may be
spread over additional waves, and the new waves may wait for earlier stand-ins to
warm up. Every candidate is checked with the same deterministic wave engine as a
normal rehearsal, including whole-wave rollback, so a suggestion that passes the
search still passes when the user retries it independently.
"""
from . import RULESET, scenario
from .fields import integer
from .state import State
from .timeline import pending
from .wave import rehearse

# Bounds keep the search deterministic and small enough for the request lifecycle.
MAX_EXTRA_LIMIT = 8
WAIT_CHOICE_CAP = 6
TRIAL_CAP = 4_000
HARD_BLOCKERS = {'target_offline', 'pinned_pod'}


def parse_limit(raw):
    if raw is None:
        return 2
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        raw = int(raw)
    return integer(raw, '最多新增波次', 0, MAX_EXTRA_LIMIT)


def ordered_partitions(nodes, groups):
    """All contiguous cuts that keep the original node order."""
    if groups == 1:
        return [[list(nodes)]]
    result = []
    for cut in range(1, len(nodes) - groups + 2):
        for rest in ordered_partitions(nodes[cut:], groups - 1):
            result.append([list(nodes[:cut]), *rest])
    return result


def wait_choices(state):
    """Zero plus the next stand-in warmup moments relative to the clock."""
    current = state.minute
    moments = sorted({event['minute'] - current for event in pending(state)
                      if event['minute'] > current})
    positive = [delay for delay in moments if delay > 0][:WAIT_CHOICE_CAP]
    return sorted({0, *positive})


def advise(snapshot, waves, stress, max_extra):
    """Search retry plans for the first blocked wave.

    Returns the frozen prefix plus the Pareto frontier of feasible revisions. An
    empty frontier means the bound or the snapshot allows no retry.
    """
    max_extra = parse_limit(max_extra)
    reserves = scenario.reservations(stress)
    state = State.from_snapshot(snapshot, stress['offline'])
    blocked_index = None
    blocked_result = None
    for index, wave in enumerate(waves):
        before = state.clone()
        next_state, result = rehearse(snapshot, state, wave, reserves)
        if result['status'] == 'blocked':
            blocked_index = index
            blocked_result = result
            state = before
            break
        state = next_state

    if blocked_index is None:
        return {'status': 'not_blocked', 'ruleset': RULESET, 'max_extra_waves': max_extra,
                'blocked_wave': None, 'options': [], 'original_plan': waves,
                'trials': 0, 'capped': False, 'blocker_counts': {},
                'waiting_can_help': False, 'placement_only': False}

    blocked_wave = waves[blocked_index]
    blocked_code = blocked_result['blocker']['code']
    search = SearchContext(snapshot, stress, reserves, waves, blocked_index, blocked_wave)

    if blocked_code in HARD_BLOCKERS:
        return search.report(max_extra, [], blocked_result, reason='hard_blocker',
                             waiting_can_help=False)

    max_groups = min(len(blocked_wave['nodes']), max_extra + 1)
    for groups in range(1, max_groups + 1):
        if search.trials >= TRIAL_CAP:
            break
        for partition in ordered_partitions(blocked_wave['nodes'], groups):
            search.descend(partition, 0, state.clone(), [])
            if search.trials >= TRIAL_CAP:
                break

    options = pareto(list(search.options.values()))
    waiting_can_help = any(option['uses_wait'] for option in options) or search.wait_unlocked
    return search.report(max_extra, options, blocked_result, reason='searched',
                         waiting_can_help=waiting_can_help)


class SearchContext:
    def __init__(self, snapshot, stress, reserves, waves, blocked_index, blocked_wave):
        self.snapshot = snapshot
        self.stress = stress
        self.reserves = reserves
        self.waves = waves
        self.blocked_index = blocked_index
        self.blocked_wave = blocked_wave
        self.options = {}
        self.trials = 0
        self.blocker_counts = {}
        self.wait_unlocked = False

    def descend(self, partition, group, state, assembled):
        if self.trials >= TRIAL_CAP:
            return
        nodes = partition[group]
        # The first new group starts from the blocked wave's own wait; later
        # groups choose among warmup moments so the search stays finite.
        choices = [self.blocked_wave['wait']] if group == 0 else wait_choices(state)
        for wait in choices:
            if self.trials >= TRIAL_CAP:
                return
            self.trials += 1
            next_state, result = rehearse(self.snapshot, state.clone(),
                                          {'nodes': nodes, 'wait': wait}, self.reserves)
            if result['status'] == 'blocked':
                code = result['blocker']['code']
                self.blocker_counts[code] = self.blocker_counts.get(code, 0) + 1
                if code == 'budget':
                    self._recover_with_wait(partition, group, state, assembled, nodes, wait)
                continue
            if group == 0 and wait != self.blocked_wave['wait']:
                self.wait_unlocked = True
            next_assembled = [*assembled, {'nodes': nodes, 'wait': wait}]
            if group + 1 == len(partition):
                self._record(partition, next_assembled, next_state)
            else:
                self.descend(partition, group + 1, next_state, next_assembled)

    def _recover_with_wait(self, partition, group, state, assembled, nodes, failed_wait):
        """A later warmup can repair a pure budget block, never a placement block."""
        for wait in wait_choices(state):
            if wait <= failed_wait or self.trials >= TRIAL_CAP:
                continue
            self.trials += 1
            next_state, result = rehearse(self.snapshot, state.clone(),
                                          {'nodes': nodes, 'wait': wait}, self.reserves)
            if result['status'] == 'blocked':
                code = result['blocker']['code']
                self.blocker_counts[code] = self.blocker_counts.get(code, 0) + 1
                if code != 'budget':
                    return
                continue
            self.wait_unlocked = True
            next_assembled = [*assembled, {'nodes': nodes, 'wait': wait}]
            if group + 1 == len(partition):
                self._record(partition, next_assembled, next_state)
            else:
                self.descend(partition, group + 1, next_state, next_assembled)
            return

    def _record(self, partition, new_waves, state_after):
        """Replay the whole revised plan so the stored result is independently usable."""
        revised = [*self.waves[:self.blocked_index], *new_waves,
                   *self.waves[self.blocked_index + 1:]]
        revised = scenario.read({'waves': revised}, self.snapshot)
        from .rehearsal import simulate
        full = simulate(self.snapshot, revised, self.stress)
        if full['status'] != 'completed':
            return
        signature = tuple((tuple(wave['nodes']), wave['wait']) for wave in new_waves)
        if signature in self.options:
            return
        original = self.blocked_wave['nodes']
        ordered = [node for group in partition for node in group] == original
        added_wait = sum(wave['wait'] for wave in new_waves) - self.blocked_wave['wait']
        self.options[signature] = {
            'extra_waves': len(new_waves) - 1,
            'end_minute': full['end_minute'],
            'added_wait_minutes': added_wait,
            'node_order_preserved': ordered,
            'uses_wait': added_wait > 0,
            'split_into': [{'nodes': group['nodes'], 'wait': group['wait']} for group in new_waves],
            'revised_plan': revised,
            'result': full,
        }

    def report(self, max_extra, options, blocked_result, reason, waiting_can_help):
        placement_only = ('no_placement' in self.blocker_counts
                          and all(code == 'no_placement' for code in self.blocker_counts))
        return {
            'status': 'blocked',
            'ruleset': RULESET,
            'reason': reason,
            'max_extra_waves': max_extra,
            'blocked_wave': {'index': self.blocked_index + 1, **self.blocked_wave,
                             'blocker': blocked_result['blocker']},
            'frozen_prefix_size': self.blocked_index,
            'original_plan': self.waves,
            'options': options,
            'trials': self.trials,
            'capped': self.trials >= TRIAL_CAP,
            'blocker_counts': dict(sorted(self.blocker_counts.items())),
            'waiting_can_help': waiting_can_help,
            'placement_only': placement_only,
        }


def pareto(options):
    """Keep plans not dominated on both extra waves and completion time."""
    frontier = []
    for candidate in options:
        dominated = any(
            other is not candidate
            and other['extra_waves'] <= candidate['extra_waves']
            and other['end_minute'] <= candidate['end_minute']
            and (other['extra_waves'] < candidate['extra_waves']
                 or other['end_minute'] < candidate['end_minute'])
            for other in options)
        if not dominated:
            frontier.append(candidate)
    return sorted(frontier, key=lambda item: (item['extra_waves'], item['end_minute'],
                                              item['added_wait_minutes']))
