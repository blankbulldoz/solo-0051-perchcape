
def advance(state, delay):
    """Return a state advanced by ``delay`` minutes plus the replicas that warmed up meanwhile.

    The incoming state is left untouched so a caller can look at a trial without
    consuming the plan's previous checkpoint.
    """
    minute = state.minute + delay
    recovered = sorted((dict(pod=key, node=replica.node, minute=replica.ready_at)
                        for key, replica in state.replicas.items()
                        if replica.ready_at is not None and state.minute < replica.ready_at <= minute
                        and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))
    return state.advanced(minute), recovered


def pending(state):
    return sorted((dict(pod=key, node=replica.node, minute=replica.ready_at)
                   for key, replica in state.replicas.items()
                   if replica.ready_at is not None and replica.ready_at > state.minute
                   and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))
