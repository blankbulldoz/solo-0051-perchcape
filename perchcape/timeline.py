
def recovered(state, delay):
    start = state.minute
    stop = start + delay
    return sorted((dict(pod=key, node=replica.node, minute=replica.ready_at)
                   for key, replica in state.replicas.items()
                   if replica.ready_at is not None and start < replica.ready_at <= stop
                   and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))


def pending(state):
    return sorted((dict(pod=key, node=replica.node, minute=replica.ready_at)
                   for key, replica in state.replicas.items()
                   if replica.ready_at is not None and replica.ready_at > state.minute
                   and replica.node not in state.offline), key=lambda event: (event['minute'], event['pod']))
