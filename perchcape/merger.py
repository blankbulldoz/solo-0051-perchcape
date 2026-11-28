"""把多个团队的维护候选合并为共享维护时刻表。

候选档案在审批期间保持原样；只有合并预演通过的安排才会进入共享时刻表。
合并完全复用逐波预演引擎，因此候选单独可执行并不保证合并后仍可执行。
"""
from . import rehearsal, scenario


def merge_waves(proposals):
    """按团队稳定排序后，把各候选的波次拼成一条共享波次序列。"""
    waves = []
    for proposal in sorted(proposals, key=lambda item: (item['team'], item['proposal'])):
        for wave in proposal['waves']:
            waves.append(dict(nodes=list(wave['nodes']), wait=wave['wait'],
                              team=proposal['team'], proposal=proposal['proposal']))
    return waves


def merge_pressure(proposals):
    """合并各候选声明的压力条件，同一节点的预留逐维相加。"""
    offline = sorted({node for proposal in proposals for node in proposal['pressure']['offline']})
    reserves = {}
    for proposal in proposals:
        for node, amount in proposal['pressure']['reserves'].items():
            current = reserves.setdefault(node, dict(cpu=0, memory=0, slots=0))
            for dimension in current:
                current[dimension] += amount.get(dimension, 0)
    return dict(offline=offline, reserves=reserves)


def wave_owners(waves):
    return {index: (wave.get('team'), wave.get('proposal'))
            for index, wave in enumerate(waves, start=1)}


def clean_waves(waves):
    """剥离审批标注，恢复预演引擎所需的纯波次结构。"""
    return [dict(nodes=wave['nodes'], wait=wave['wait']) for wave in waves]


def collect_overlaps(waves):
    """同一节点出现在多个候选里即构成维护目标重叠。"""
    owners = {}
    conflicts = []
    for index, wave in enumerate(waves, start=1):
        for node in wave['nodes']:
            entry = owners.setdefault(node, [])
            for prior in entry:
                conflicts.append(dict(code='maintenance_overlap', node=node,
                                      teams=sorted({prior['team'], wave['team']}),
                                      proposals=sorted({prior['proposal'], wave['proposal']}),
                                      waves=sorted({prior['index'], index})))
            entry.append(dict(team=wave.get('team'), proposal=wave.get('proposal'), index=index))
    return conflicts


def evaluate(snapshot, proposals):
    """合并预演：先做静态重叠检查，再以完整共享序列驱动逐波引擎。

    返回带归属标注的波次结果和可读冲突列表。冲突按波次稳定排序，
    阻断点之后的波次保持 skipped，不会被误判为冲突。
    """
    merged = merge_waves(proposals)
    owners = wave_owners(merged)
    conflicts = collect_overlaps(merged)
    stress = scenario.pressure(merge_pressure(proposals), snapshot)
    result = rehearsal.simulate(snapshot, clean_waves(merged), stress)
    blocked_index = next((wave['index'] for wave in result['waves']
                          if wave['status'] == 'blocked'), None)
    for wave in result['waves']:
        team, proposal = owners[wave['index']]
        wave['team'] = team
        wave['proposal'] = proposal
        if wave['status'] == 'blocked' and wave['blocker'] is not None:
            conflicts.append(dict(code='merged_rehearsal_blocked', wave=wave['index'],
                                  teams=[team], proposals=[proposal],
                                  blocker=wave['blocker']))
    conflicts.sort(key=lambda row: (row.get('wave', -1), row['code'], row.get('node', '')))
    return dict(merged_waves=merged, pressure=stress, result=result, conflicts=conflicts,
                blocked_wave=blocked_index)
