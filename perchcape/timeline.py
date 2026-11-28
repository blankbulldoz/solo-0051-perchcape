from .clock import format_clock


def _event(state, key, replica):
    event = dict(pod=key, node=replica.node, minute=replica.ready_at)
    if state.schedule is not None:
        event['clock'] = format_clock(state.schedule['origin'] + replica.ready_at)
    return event


def advance(state, delay):
    start = state.minute
    state.minute += delay
    return sorted((_event(state, key, replica)
                   for key, replica in state.replicas.items()
                   if replica.ready_at is not None and start < replica.ready_at <= state.minute
                   and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))


def pending(state):
    return sorted((_event(state, key, replica)
                   for key, replica in state.replicas.items()
                   if replica.ready_at is not None and replica.ready_at > state.minute
                   and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))
