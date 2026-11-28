

def advance(state, delay):
    start = state.minute
    state.minute += delay
    recovered = sorted((dict(pod=key, node=replica.node, minute=replica.ready_at)
                        for key, replica in state.replicas.items()
                        if replica.ready_at is not None and start < replica.ready_at <= state.minute
                        and replica.node not in state.offline),
                       key=lambda event: (event['minute'], event['pod']))
    retired = []
    if state.scale is not None:
        # 真实副本到 lag 才消失：消失后腾出节点容量，且不再计入预算分子。
        retired = state.scale.advance(state.replicas, state.minute)
    return recovered + sorted(retired, key=lambda event: (event['minute'], event['pod']))


def pending(state):
    warming = [dict(pod=key, node=replica.node, minute=replica.ready_at, kind='warming')
               for key, replica in state.replicas.items()
               if replica.ready_at is not None and replica.ready_at > state.minute
               and replica.node not in state.offline]
    retiring = [dict(pod=key, node=state.replicas[key].node, minute=at, kind='retiring')
                for key, at in (state.scale.pending.items() if state.scale is not None else ())
                if key in state.replicas]
    return sorted(warming + retiring, key=lambda event: (event['minute'], event['pod']))
