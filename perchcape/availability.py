from .budget_policy import matches, threshold
from .identity import scoped


def check(budgets, workloads, state, evicted):
    scale = state.scale
    rows = []
    for budget in budgets:
        selected = {key: replica for key, replica in state.replicas.items() if matches(budget, replica.pod)}
        owners = {f'{replica.pod["namespace"]}/{replica.pod["owner"]}' for replica in selected.values()}
        if scale is not None:
            # 缩容已申报时，百分比预算的分母立即按新期望数计算，即使真实副本尚未消失。
            desired = scale.workload_desired(owners)
        else:
            desired = sum(workloads[key]['desired'] for key in owners)
        minimum = threshold(budget, desired)
        ready = sorted(key for key, replica in selected.items() if state.is_ready(replica))
        losses = sorted(set(ready).intersection(evicted))
        affected = sorted(set(selected).intersection(evicted))
        rows.append(dict(budget=scoped(budget), desired=desired, minimum=minimum, ready=len(ready),
                         after=len(ready) - len(losses), lost=losses, affected=affected,
                         allowed=not losses or len(ready) - len(losses) >= minimum))
    return rows
