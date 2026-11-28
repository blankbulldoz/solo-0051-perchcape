"""Continue a partially executed rehearsal against a fresh cluster sample.

Previous evidence is never trusted on its own: every action the old evidence
marked completed is re-checked against the pods, nodes and volumes the new
snapshot actually reports.  Confirmed actions are inherited as-is and are not
planned a second time.  Actions without matching evidence are rejected and must
be explicitly retried or dropped before the remaining waves may run.

The continuation clock starts at the new snapshot (minute 0).  Readiness,
capacity and budget contribution of inherited replacements therefore come from
the snapshot itself, not from the old prediction.
"""
from . import RULESET, difference, scenario
from .availability import check
from .errors import InputError
from .fields import obj, text
from .state import State
from .timeline import pending
from .volumes import incompatible
from .wave import rehearse


def _managed_on(snapshot, name):
    return sorted(key for key, pod in snapshot.by('pods').items()
                  if pod['node'] == name and pod['mode'] == 'managed')


def _target(prior, current, name):
    """Decide whether a completed wave's node still counts as drained."""
    before = prior.by('nodes').get(name)
    after = current.by('nodes').get(name)
    managed = _managed_on(current, name)
    reasons = []
    if after is None:
        instance = 'absent'
        reasons.append(dict(code='node_absent', node=name))
    elif before is None:
        instance = 'unknown'
        reasons.append(dict(code='node_unknown', node=name))
    elif before['uid'] != after['uid']:
        instance = 'replaced'
        reasons.append(dict(code='node_replaced', node=name,
                            before=before['uid'], after=after['uid']))
    else:
        instance = 'same'
    if managed:
        reasons.append(dict(code='managed_pods_present', node=name, pods=managed))
    return dict(node=name, instance=instance,
                uid_before=before['uid'] if before else None,
                uid_after=after['uid'] if after else None,
                managed_after=managed, drained=not reasons, reasons=reasons)


def _move(prior, current, move):
    """Re-check one completed action against the actual snapshot."""
    key = move['pod']
    before = prior.by('pods').get(key)
    actual = current.by('pods').get(key)
    predicted = dict(from_node=move['from_node'], to_node=move['to_node'],
                     ready_at=move.get('ready_at'),
                     uid=before['uid'] if before else None,
                     owner=before['owner'] if before else None,
                     mode=before['mode'] if before else 'managed',
                     request=before['request'] if before else None,
                     volumes=sorted(before['volumes']) if before else [])
    reasons, drift, row = [], [], None
    if actual is None:
        reasons.append(dict(code='pod_absent', pod=key))
    else:
        node = current.by('nodes')[actual['node']]
        if actual['node'] == move['from_node']:
            reasons.append(dict(code='still_on_source', pod=key, node=actual['node']))
        if actual['node'] != move['to_node']:
            reasons.append(dict(code='wrong_node', pod=key, node=actual['node'],
                                expected=move['to_node']))
        if actual['mode'] != predicted['mode']:
            reasons.append(dict(code='mode_changed', pod=key,
                                before=predicted['mode'], after=actual['mode']))
        if actual['owner'] != predicted['owner']:
            reasons.append(dict(code='owner_changed', pod=key,
                                before=predicted['owner'], after=actual['owner']))
        wrong = incompatible(actual, node, current.by('volumes'))
        if wrong:
            reasons.append(dict(code='volume_zone', pod=key, volumes=wrong, zone=node['zone']))
        if actual['node'] != move['to_node']:
            drift.append('node')
        if actual['uid'] != predicted['uid']:
            drift.append('instance')
        if sorted(actual['volumes']) != predicted['volumes']:
            drift.append('volume')
        if predicted['request'] is not None and actual['request'] != predicted['request']:
            drift.append('request')
        if not actual['ready']:
            drift.append('readiness')
        row = dict(pod=key, uid=actual['uid'], node=actual['node'], ready=actual['ready'],
                   request=actual['request'], volumes=actual['volumes'],
                   owner=actual['owner'], mode=actual['mode'])
    return dict(pod=key, status='confirmed' if not reasons else 'unconfirmed',
                predicted=predicted, actual=row, drift=drift, reasons=reasons)


def analyze(record, prior, current):
    """Classify every wave of the previous run against the actual snapshot."""
    entries, inherited, rejected, drained, confirmed = [], [], [], [], []
    for wave in record['result']['waves']:
        index, nodes = wave['index'], wave['nodes']
        if wave['status'] == 'dropped':
            entries.append(dict(index=index, nodes=nodes, status='dropped', previous='dropped',
                                minute=None, targets=[], moves=[], reasons=[]))
            continue
        if wave['status'] not in ('completed', 'inherited'):
            entries.append(dict(index=index, nodes=nodes, status='unfinished',
                                previous=wave['status'], minute=None,
                                targets=[], moves=[], reasons=[]))
            continue
        targets = [_target(prior, current, name) for name in nodes]
        moves = [_move(prior, current, move) for move in wave.get('moves', [])]
        reasons = [reason for target in targets for reason in target['reasons']]
        reasons += [reason for move in moves for reason in move['reasons']]
        status = 'rejected' if reasons else 'inherited'
        if status == 'inherited':
            inherited.append(index)
            drained.extend(nodes)
            confirmed.extend(dict(move['actual'], from_node=move['predicted']['from_node'])
                             for move in moves if move['status'] == 'confirmed')
        else:
            rejected.append(index)
        entries.append(dict(index=index, nodes=nodes, status=status, previous=wave['status'],
                            minute=wave.get('minute'), targets=targets,
                            moves=moves, reasons=reasons))

    moved = {move['pod'] for entry in entries for move in entry['moves']}
    changes = difference.compare(prior, current)['changes']
    return dict(previous=dict(snapshot=prior.id, ruleset=record['inputs'].get('ruleset')),
                snapshot=current.id, waves=entries,
                inherited=inherited, rejected=rejected,
                drained=sorted(drained),
                confirmed=sorted(confirmed, key=lambda row: row['pod']),
                budgets=check(current.data['budgets'], current.by('workloads'),
                              State.from_snapshot(current, frozenset()), ()),
                drift=dict(nodes=changes['nodes'],
                           pods=[entry for entry in changes['pods'] if entry['key'] in moved]))


def read_decisions(raw, rejected):
    value = obj(raw if raw is not None else {}, '继承处置')
    allowed = {str(index) for index in rejected}
    choices = {}
    for key in value:
        if key not in allowed:
            detail = '、'.join(sorted(allowed)) if allowed else '本次没有'
            raise InputError(f'继承处置只能处理被否决的波次（{detail}）')
        choice = text(value[key], '继承处置')
        if choice not in ('retry', 'drop'):
            raise InputError('继承处置必须是 retry 或 drop')
        choices[key] = choice
    return dict(sorted(choices.items(), key=lambda item: int(item[0])))


def _row(index, wave, status, origin, moves=(), retained=(), budgets=(), minute=None):
    return dict(index=index, nodes=wave['nodes'], wait=wave['wait'], status=status,
                origin=origin, minute=minute, moves=list(moves), retained=sorted(retained),
                budgets=list(budgets), recovered=[], blocker=None)


def _retained(entry, current):
    return [key for key, pod in current.by('pods').items()
            if pod['node'] in entry['nodes'] and pod['mode'] != 'managed']


def _inherited_row(index, wave, entry, current, state):
    moves = [dict(pod=move['pod'], from_node=move['predicted']['from_node'],
                  to_node=move['actual']['node'], ready_at=None, generation=None,
                  inherited=True, ready=move['actual']['ready'], drift=move['drift'])
             for move in entry['moves']]
    budgets = check(current.data['budgets'], current.by('workloads'), state, ())
    return _row(index, wave, 'inherited', 'previous', moves=moves,
                retained=_retained(entry, current), budgets=budgets)


def derive(record, prior, current, ledger, decisions, stress):
    """Execute only the unfinished waves; inherited waves are never re-planned."""
    waves = {index: wave for index, wave in enumerate(record['inputs']['waves'], start=1)}
    required = [index for index in ledger['rejected'] if str(index) not in decisions]
    known = current.by('nodes')
    state = State.from_snapshot(current, stress['offline'])
    state.drained = set(ledger['drained'])
    reserves = scenario.reservations(stress)
    results, blocked = [], False
    for entry in ledger['waves']:
        index, wave = entry['index'], waves[entry['index']]
        origin = 'planned' if entry['status'] == 'unfinished' else 'previous'
        if entry['status'] == 'inherited':
            results.append(_inherited_row(index, wave, entry, current, state))
            continue
        if entry['status'] == 'dropped':
            results.append(_row(index, wave, 'dropped', 'previous'))
            continue
        if entry['status'] == 'rejected':
            choice = decisions.get(str(index))
            if choice == 'drop':
                results.append(_row(index, wave, 'dropped', 'previous'))
                continue
            if choice != 'retry':
                results.append(_row(index, wave, 'held', 'previous'))
                continue
        if required:
            results.append(_row(index, wave, 'held', origin))
            continue
        if blocked:
            results.append(_row(index, wave, 'skipped', origin))
            continue
        absent = sorted(set(wave['nodes']) - known.keys())
        if absent:
            blocked = True
            results.append(_row(index, wave, 'blocked', origin)
                           | dict(blocker=dict(code='target_absent', nodes=absent)))
            continue
        state, fact = rehearse(current, state, wave, reserves)
        blocked = fact['status'] == 'blocked'
        results.append(dict(index=index, **fact, origin=origin))
    status = 'needs_decision' if required else ('blocked' if blocked else 'completed')
    return dict(ruleset=RULESET, status=status, waves=results,
                decisions=decisions, decisions_required=required,
                inheritance=ledger, drained=sorted(state.drained),
                end_minute=state.minute, pending=pending(state),
                availability=check(current.data['budgets'], current.by('workloads'), state, ()))
