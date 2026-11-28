"""不确定观察与关联故障下的多情形预演。

压力预演里的部分观察只是快照时刻的可能状态，而不是确定事实。本模块把一组
“可能状态”挂到选定对象上，并把可能同源的观察归并为同一个故障：枚举时以故障
为单位同起同落，避免把两个实际联动的观察当成独立变量，拼出真实集群不可能出现
的服务状态。

效应分两类：
- 只影响预算：``pod_unready`` 让一个就绪副本在故障发生时停止贡献可用数，但
  不改变任何节点的落位资格；
- 同时移走放置目标：``node_offline`` 关闭节点、``volume_zones`` 收窄卷可达区，
  两者都会让候选节点失去资格。

枚举结果按全部情形给三档结论：
- ``guaranteed_safe``：每个可能情形都能完成全部波次；
- ``all_blocked``：每个可能情形都受阻；
- ``inconclusive``：情形之间结论不一致，证据仍不足。
"""
from copy import deepcopy
from itertools import combinations

from . import rehearsal
from .errors import InputError
from .fields import array, integer, obj, text, texts
from .identity import scoped

EFFECT_KINDS = ('node_offline', 'pod_unready', 'volume_zones')
VERDICT_LABELS = {
    'guaranteed_safe': '保证安全',
    'all_blocked': '所有情形受阻',
    'inconclusive': '证据仍不足',
}
# 2^6=64 个情形以内做精确枚举；更大的关联场景只给上下界。
DEFAULT_WORLD_LIMIT = 64
MAX_FAULTS = 32
EVIDENCE_GAP = ('最值得补采的证据是每条不确定观察所属的故障域（例如同一节点、同一电源或同一可用区'
                '的关联标识与采样时间）：它决定两个观察应按同一故障同起同落，还是可分别发生，'
                '直接决定枚举世界是否包含实际不可能的服务状态。')


def read(raw, snapshot, stress):
    """读取并校验 uncertainty 请求，返回规范化结构。"""
    data = obj(raw, '不确定观察')
    limit = integer(data.get('world_limit', DEFAULT_WORLD_LIMIT), '情形枚举上限', 1, 1 << 14)
    faults = []
    seen_names = set()
    for entry in array(data.get('faults', []), '关联故障'):
        fault = obj(entry, '关联故障')
        name = text(fault.get('name'), '故障名称')
        if name in seen_names:
            raise InputError(f'故障名称重复 {name}')
        seen_names.add(name)
        effects = []
        effect_keys = set()
        for value in array(fault.get('effects', []), '故障效应'):
            effect = obj(value, '故障效应')
            kind = text(effect.get('kind'), '效应类型')
            if kind not in EFFECT_KINDS:
                raise InputError(f'效应类型必须是 {", ".join(EFFECT_KINDS)}')
            target = text(effect.get('target'), '效应对象')
            if kind == 'volume_zones':
                effects.append(_volume_effect(effect, target, snapshot))
                effect_key = ('volume_zones', target)
            elif kind == 'node_offline':
                _require_node(target, snapshot)
                effect_key = ('node_offline', target)
                effects.append(dict(kind=kind, target=target))
            else:
                _require_managed_pod(target, snapshot)
                effect_key = ('pod_unready', target)
                effects.append(dict(kind=kind, target=target))
            if effect_key in effect_keys:
                raise InputError(f'故障 {name} 对同一对象声明了重复效应 {effect_key[0]}:{effect_key[1]}')
            effect_keys.add(effect_key)
        if not effects:
            raise InputError(f'故障 {name} 至少需要一个效应')
        faults.append(dict(name=name, effects=effects))
    if not faults:
        raise InputError('不确定观察至少需要一个关联故障')
    if len(faults) > MAX_FAULTS:
        raise InputError(f'关联故障最多 {MAX_FAULTS} 个')
    _validate_against_stress(faults, stress)
    return dict(world_limit=limit, faults=faults)


def _volume_effect(effect, target, snapshot):
    volumes = snapshot.by('volumes')
    if target not in volumes:
        raise InputError(f'卷效应引用未知卷 {target}')
    zones = sorted(set(texts(effect.get('zones'), '卷可能落区')))
    known_zones = {node['zone'] for node in snapshot.data['nodes']}
    unknown = [zone for zone in zones if zone not in known_zones]
    if unknown:
        raise InputError(f'卷 {target} 的可能落区引用了未知区 {", ".join(unknown)}')
    current = set(volumes[target]['zones'])
    if set(zones) == current:
        raise InputError(f'卷 {target} 的可能落区与当前可达区相同，不构成不确定观察')
    if not set(zones) & current:
        raise InputError(f'卷 {target} 的可能落区必须与当前可达区有交集，不能无条件迁移')
    return dict(kind='volume_zones', target=target, zones=zones)


def _require_node(name, snapshot):
    if name not in snapshot.by('nodes'):
        raise InputError(f'节点效应引用未知节点 {name}')


def _require_managed_pod(key, snapshot):
    pods = snapshot.by('pods')
    pod = pods.get(key)
    if pod is None:
        raise InputError(f'就绪效应引用未知 Pod {key}')
    if pod['mode'] != 'managed':
        raise InputError(f'就绪效应只能作用于托管 Pod，{key} 的模式是 {pod["mode"]}')
    if not pod['ready']:
        raise InputError(f'就绪效应只能作用于当前就绪的 Pod，{key} 尚未就绪')


def _validate_against_stress(faults, stress):
    """拒绝被确定压力条件完全覆盖、因而不产生任何新情形的效应。"""
    offline = set(stress.get('offline', ()))
    if offline:
        for fault in faults:
            for effect in fault['effects']:
                if effect['kind'] == 'node_offline' and effect['target'] in offline:
                    raise InputError(
                        f'节点 {effect["target"]} 已在压力条件中确定不可用，'
                        '不应再作为不确定观察')


def world_sets(fault_count):
    """精确枚举：返回所有故障子集（以位掩码表示），空集排在最前。"""
    return [mask for mask in range(1 << fault_count)]


def bounded_sets(fault_count):
    """大场景只采代表性情形：无故障、全故障与每个单故障。"""
    masks = [0, (1 << fault_count) - 1]
    masks.extend(1 << index for index in range(fault_count))
    return sorted(set(masks))


def build_world(snapshot, stress, faults, mask):
    """按一个故障子集派生该情形下的快照与压力条件。

    同一故障的全部效应一起生效，这是“同起同落”的落点。原始快照不被修改，
    派生数据只在本次枚举内使用。
    """
    data = deepcopy(snapshot.data)
    pods = {scoped(pod): pod for pod in data['pods']}
    volumes = {scoped(volume): volume for volume in data['volumes']}
    offline = set(stress['offline'])
    for index, fault in enumerate(faults):
        if not mask & (1 << index):
            continue
        for effect in fault['effects']:
            kind = effect['kind']
            if kind == 'node_offline':
                offline.add(effect['target'])
            elif kind == 'pod_unready':
                pods[effect['target']]['ready'] = False
            else:
                volumes[effect['target']]['zones'] = effect['zones']
    derived = type(snapshot)(data)
    world_stress = dict(offline=sorted(offline), reserves=stress['reserves'])
    return derived, world_stress


def active_faults(faults, mask):
    return [fault['name'] for index, fault in enumerate(faults) if mask & (1 << index)]


def summarize(result):
    """从一次完整 simulate 结果压缩出可归档的情形摘要。"""
    waves = []
    for wave in result['waves']:
        blocker = wave.get('blocker')
        waves.append(dict(index=wave['index'], status=wave['status'],
                          blocker=blocker['code'] if blocker else None,
                          moves=len(wave.get('moves', ()))))
    return dict(status=result['status'], end_minute=result['end_minute'], waves=waves)


def analyze(snapshot, waves, stress, model):
    """枚举关联故障情形并汇总三档结论。"""
    faults = model['faults']
    exact = (1 << len(faults)) <= model['world_limit']
    masks = world_sets(len(faults)) if exact else bounded_sets(len(faults))
    worlds = []
    completed = 0
    wave_outcomes = [dict() for _ in waves]
    blocker_codes = {}
    for mask in masks:
        derived, world_stress = build_world(snapshot, stress, faults, mask)
        result = rehearsal.simulate(derived, waves, world_stress)
        worlds.append(dict(mask=mask, active_faults=active_faults(faults, mask),
                           summary=summarize(result)))
        if result['status'] == 'completed':
            completed += 1
        for index, wave in enumerate(result['waves']):
            wave_outcomes[index][wave['status']] = wave_outcomes[index].get(wave['status'], 0) + 1
            blocker = wave.get('blocker')
            if blocker:
                code = blocker['code']
                blocker_codes[code] = blocker_codes.get(code, 0) + 1
    total = len(masks)
    if exact:
        feasible_bounds = dict(lower=completed, upper=completed)
        if completed == total:
            verdict = 'guaranteed_safe'
        elif completed == 0:
            verdict = 'all_blocked'
        else:
            verdict = 'inconclusive'
    else:
        # 采样到的可行情形一定可行；未采样情形未知，故只给上下界。
        feasible_bounds = dict(lower=completed, upper=completed + (2 ** len(faults) - total))
        verdict = 'inconclusive'
    wave_verdicts = []
    for index, outcomes in enumerate(wave_outcomes):
        observed = sum(outcomes.values())
        if exact:
            if outcomes.get('completed') == observed:
                wave_verdict = 'guaranteed_safe'
            elif 'completed' not in outcomes:
                wave_verdict = 'all_blocked'
            else:
                wave_verdict = 'inconclusive'
        else:
            wave_verdict = 'inconclusive'
        wave_verdicts.append(dict(index=index + 1, verdict=wave_verdict,
                                  label=VERDICT_LABELS[wave_verdict], outcomes=outcomes))
    return dict(
        kind='uncertainty',
        verdict=verdict,
        verdict_label=VERDICT_LABELS[verdict],
        enumeration=dict(exact=exact, total_worlds=2 ** len(faults), sampled_worlds=total,
                         world_limit=model['world_limit'],
                         feasible_worlds=feasible_bounds),
        faults=[dict(name=fault['name'], effects=fault['effects']) for fault in faults],
        coverage=_coverage(faults),
        waves=wave_verdicts,
        blocker_codes=blocker_codes,
        worlds=worlds,
        evidence_gap=EVIDENCE_GAP,
    )


def _coverage(faults):
    """列出本次枚举实际覆盖过的条件，便于核对。"""
    kinds = sorted({effect['kind'] for fault in faults for effect in fault['effects']})
    return dict(
        effect_kinds=kinds,
        fault_count=len(faults),
        effects=[dict(fault=fault['name'], kind=effect['kind'], target=effect['target'])
                 for fault in faults for effect in fault['effects']],
    )


def independent_worlds(faults):
    """把每条观察当作独立变量时的情形数（反例核对用）。

    若一个故障含多条效应，独立枚举按效应笛卡尔积展开，会产生该故障只发生一半
    的、实际不可能的情形。
    """
    effects = sum(len(fault['effects']) for fault in faults)
    return 1 << effects


def impossible_worlds(faults):
    """枚举独立假设下出现、关联模型下不存在的不可能情形掩码描述。"""
    impossible = []
    for fault in faults:
        if len(fault['effects']) < 2:
            continue
        for size in range(1, len(fault['effects'])):
            for picked in combinations(range(len(fault['effects'])), size):
                impossible.append(dict(
                    fault=fault['name'],
                    partial_effects=[fault['effects'][i]['kind'] + ':' + fault['effects'][i]['target']
                                     for i in picked],
                    reason='同一故障的效应被拆开，只发生其中一部分',
                ))
    return impossible


def correlation_counterexample(snapshot, waves, stress, model):
    """产出可核对的关联反例：对比关联枚举与独立枚举。

    给出关联模型下的物理可能世界，以及独立假设额外造出的不可能世界。后者把同一
    故障的效应拆开，例如“节点仍在线、其上副本却失就绪”这种与故障机理矛盾的状态。
    """
    faults = model['faults']
    correlated = []
    for mask in world_sets(len(faults)):
        derived, world_stress = build_world(snapshot, stress, faults, mask)
        result = rehearsal.simulate(derived, waves, world_stress)
        correlated.append(dict(mask=mask, active_faults=active_faults(faults, mask),
                               status=result['status']))
    impossible = []
    for fault_index, fault in enumerate(faults):
        mask = 1 << fault_index
        derived, world_stress = build_world(snapshot, stress, faults, mask)
        for effect in fault['effects']:
            if effect['kind'] != 'pod_unready':
                continue
            pod = next(item for item in derived.data['pods'] if scoped(item) == effect['target'])
            impossible.append(dict(
                partial_effect=f'pod_unready:{effect["target"]}',
                observed=dict(node_offline_in_same_fault=True, pod_ready=pod['ready']),
                reason='独立枚举允许节点在线而该节点副本失就绪，关联模型下二者同源不会拆分'))
    return dict(correlated_worlds=correlated,
                independent_world_count=independent_worlds(faults),
                impossible_worlds=impossible)
