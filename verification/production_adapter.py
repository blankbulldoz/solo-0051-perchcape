"""生产策略与生产试算入口的适配层。

校验器通过这里调用真实生产代码，避免在校验器里复制生产逻辑：

* :func:`greedy_assign` 在与穷举器相同的分支上运行生产贪心放置
  ``perchcape.placement.assign``，原样返回它的 moves / blocker；
* :func:`run_production_rehearsal` 走完整生产试算 ``rehearsal.simulate``，
  用于核对失败时档案状态是否干净（没有半波提交）。
"""
from __future__ import annotations

from perchcape import rehearsal, scenario
from perchcape.placement import assign as production_assign
from perchcape.scenario import reservations
from perchcape.snapshot import Snapshot
from perchcape.state import State


def _as_snapshot(snapshot):
    return snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)


def greedy_assign(snapshot, targets, pressure=None):
    """复现单个波次内生产贪心放置的输入构造，并返回其原始结论。"""
    snapshot = _as_snapshot(snapshot)
    pressure = scenario.pressure(pressure or {}, snapshot)
    state = State.from_snapshot(snapshot, pressure['offline'])
    moving = {key: replica for key, replica in state.replicas.items()
              if replica.node in set(targets) and replica.pod['mode'] == 'managed'}
    branch = state.branch(set(targets))
    for key in moving:
        del branch.replicas[key]
    moves, blocker = production_assign(snapshot, branch, moving,
                                       reservations(pressure))
    return {'moves': moves, 'blocker': blocker,
            'blocker_code': blocker['code'] if blocker else None,
            'blocked_pod': blocker.get('pod') if blocker else None,
            'attempted': blocker.get('attempted', []) if blocker else []}


def run_production_rehearsal(snapshot, waves, pressure=None):
    """通过生产试算入口模拟整套波次，返回完整业务结果。"""
    snapshot = _as_snapshot(snapshot)
    stress = scenario.pressure(pressure or {}, snapshot)
    return rehearsal.simulate(snapshot, scenario.read({'waves': waves}, snapshot), stress)


def state_inventory(snapshot, pressure=None):
    """初始状态下逐节点的 Pod 清单，作为“没有半波提交”的对照基线。"""
    snapshot = _as_snapshot(snapshot)
    pressure = scenario.pressure(pressure or {}, snapshot)
    state = State.from_snapshot(snapshot, pressure['offline'])
    inventory = {}
    for key, replica in sorted(state.replicas.items()):
        inventory.setdefault(replica.node, []).append(key)
    return {node: sorted(pods) for node, pods in sorted(inventory.items())}


def inventory_after(snapshot, sim):
    """根据试算结果的逐波 moves 复算最终逐节点 Pod 清单。

    失败波不会产生 moves，因此阻断后该清单应与初始基线完全一致；
    任何不一致都意味着有半波动作被提交。
    """
    inventory = {node: [] for node in snapshot.by('nodes')}
    for pod in snapshot.data['pods']:
        inventory[pod['node']].append(f"{pod['namespace']}/{pod['name']}")
    for wave in sim['waves']:
        for move in wave.get('moves', []):
            inventory[move['from_node']].remove(move['pod'])
            inventory.setdefault(move['to_node'], []).append(move['pod'])
    return {node: sorted(pods) for node, pods in sorted(inventory.items())}
