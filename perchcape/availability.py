from .budget_policy import matches, threshold
from .identity import scoped


def check(budgets, workloads, state, evicted):
    rows = []
    for budget in budgets:
        selected = {key: replica for key, replica in state.replicas.items() if matches(budget, replica.pod)}
        owners = {f'{replica.pod["namespace"]}/{replica.pod["owner"]}' for replica in selected.values()}
        desired = sum(workloads[key]['desired'] for key in owners)
        minimum = threshold(budget, desired)
        ready = sorted(key for key, replica in selected.items() if state.is_ready(replica))
        losses = sorted(set(ready).intersection(evicted))
        affected = sorted(set(selected).intersection(evicted))
        rows.append(dict(budget=scoped(budget), desired=desired, minimum=minimum, ready=len(ready),
                         after=len(ready) - len(losses), lost=losses, affected=affected,
                         allowed=not losses or len(ready) - len(losses) >= minimum))
    return rows
