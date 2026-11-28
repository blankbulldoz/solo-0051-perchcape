"""Re-prove historical placement evidence against a newer snapshot."""
from . import RULESET
from .nodes import capacity as node_capacity, selector_matches
from .pods import request
from .resources import Resources, total

VERDICTS = ('kept', 'review', 'broken')
WAVE_LABEL = {'blocked': '已阻断', 'skipped': '未执行'}


def hard_conditions(pod, node, volumes, offline):
    reasons = []
    if node['name'] in offline:
        reasons.append(dict(code='node_offline'))
    if not node['schedulable']:
        reasons.append(dict(code='node_closed'))
    if not selector_matches(node['labels'], pod['node_selector']):
        reasons.append(dict(code='node_selector', required=pod['node_selector']))
    taints = sorted(set(node['taints']) - set(pod['tolerations']))
    if taints:
        reasons.append(dict(code='taints', values=taints))
    missing, wrong = [], []
    for name in pod['volumes']:
        volume = volumes.get(f'{pod["namespace"]}/{name}')
        if volume is None:
            missing.append(name)
        elif node['zone'] not in volume['zones']:
            wrong.append(name)
    if missing:
        reasons.append(dict(code='volume_missing', volumes=missing))
    if wrong:
        reasons.append(dict(code='volume_zone', volumes=wrong, zone=node['zone']))
    return reasons


def node_diffs(before, after):
    diffs = []
    if after['zone'] != before['zone']:
        diffs.append(f'区由 {before["zone"]} 变为 {after["zone"]}')
    if after['labels'] != before['labels']:
        diffs.append('标签已变化')
    if after['taints'] != before['taints']:
        diffs.append('污点已变化')
    if after['schedulable'] != before['schedulable']:
        diffs.append('可调度状态已变化')
    if after['capacity'] != before['capacity']:
        parts = '、'.join(f'{kind} {before["capacity"][kind]}→{after["capacity"][kind]}'
                          for kind in ('cpu', 'memory', 'slots')
                          if before['capacity'][kind] != after['capacity'][kind])
        diffs.append(f'承载量 {parts}')
    return diffs


def assess(index, move, old, new, offline, origin_checked):
    pod_key, target = move['pod'], move['to_node']
    entry = dict(pod=pod_key, wave=index, from_node=move['from_node'], to_node=target,
                 verdict='kept', proof=[], concerns=[], reasons=[])
    pods_old, pods_new = old.by('pods'), new.by('pods')
    pod_old, pod_new = pods_old.get(pod_key), pods_new.get(pod_key)
    node_old = old.by('nodes').get(target)
    node_new = new.by('nodes').get(target)
    if pod_new is None:
        entry['reasons'].append(dict(code='pod_removed'))
    if node_new is None:
        entry['reasons'].append(dict(code='node_removed', node=target))
    if pod_new is not None and node_new is not None:
        entry['reasons'].extend(hard_conditions(pod_new, node_new, new.by('volumes'), offline))
    if pod_old is not None and pod_new is not None:
        if pod_new['uid'] != pod_old['uid']:
            entry['concerns'].append(f'Pod 已重建（UID 由 {pod_old["uid"]} 变为 {pod_new["uid"]}）')
        if pod_new['mode'] != pod_old['mode']:
            entry['concerns'].append(f'Pod 模式由 {pod_old["mode"]} 变为 {pod_new["mode"]}')
        if pod_new['owner'] != pod_old['owner']:
            entry['concerns'].append(f'所属工作负载由 {pod_old["owner"]} 变为 {pod_new["owner"]}')
        for field, label in (('request', '资源请求'), ('node_selector', '节点选择器'),
                             ('tolerations', '污点容忍'), ('volumes', '引用卷')):
            if pod_new[field] != pod_old[field]:
                entry['concerns'].append(f'Pod {label}已变化')
        if pod_key not in origin_checked and pod_new['node'] != pod_old['node']:
            entry['concerns'].append(f'现所在节点为 {pod_new["node"]}，证据假设位于 {pod_old["node"]}')
        origin_checked.add(pod_key)
    if node_old is not None and node_new is not None:
        rebuilt = node_new['uid'] != node_old['uid']
        diffs = node_diffs(node_old, node_new)
        if rebuilt and not diffs:
            entry['proof'].append(f'目标节点 {target} 仅身份变化（UID），硬条件已按新快照重新证明')
        elif diffs:
            prefix = '目标节点已重建：' if rebuilt else '目标节点：'
            entry['concerns'].append(prefix + '；'.join(diffs))
    if pod_new is not None:
        volumes_old, volumes_new = old.by('volumes'), new.by('volumes')
        for name in pod_new['volumes']:
            key = f'{pod_new["namespace"]}/{name}'
            before, after = volumes_old.get(key), volumes_new.get(key)
            if before is not None and after is not None and before['zones'] != after['zones']:
                entry['concerns'].append(
                    f'卷 {key} 允许区由 {"、".join(before["zones"])} 变为 {"、".join(after["zones"])}')
        owner = pod_new['owner']
        if owner is not None:
            key = f'{pod_new["namespace"]}/{owner}'
            before = old.by('workloads').get(key)
            after = new.by('workloads').get(key)
            if before is not None and after is not None and before['warmup'] != after['warmup']:
                entry['concerns'].append(f'回暖时长由 {before["warmup"]} 分钟变为 {after["warmup"]} 分钟')
    if node_new is not None:
        before = {key for key, pod in pods_old.items() if pod['node'] == target and key != pod_key}
        after = {key for key, pod in pods_new.items() if pod['node'] == target and key != pod_key}
        if before != after:
            entry['concerns'].append(
                f'目标节点占用由 {len(before)} 个 Pod 变为 {len(after)} 个，空闲量前提需复核')
    return entry


def prove(old, new, record):
    """Check every recorded substitute placement against the new snapshot.

    A move is `kept` when only identity changed, `review` when its premises
    shifted but still hold, and `broken` when a hard condition fails or the
    placements contending for a node no longer fit together.
    """
    inputs = record['inputs']
    pressure = inputs['pressure']
    nodes_new = new.by('nodes')
    pods_new = new.by('pods')
    offline = sorted(set(pressure['offline']) & nodes_new.keys())
    reserves = {name: Resources(**amounts) for name, amounts in pressure['reserves'].items()
                if name in nodes_new}

    notes = []
    if inputs['ruleset'] != RULESET:
        notes.append(f'证据规则版本 {inputs["ruleset"]} 与当前 {RULESET} 不同，继承判定按当前规则重证')
    moves = []
    for wave in record['result']['waves']:
        if wave['status'] != 'completed':
            notes.append(f'第 {wave["index"]} 波{WAVE_LABEL.get(wave["status"], wave["status"])}，未产生落位记录')
            continue
        moves.extend((wave['index'], move) for move in wave['moves'])

    origin_checked = set()
    assessed = [assess(index, move, old, new, offline, origin_checked) for index, move in moves]

    # Joint pass: placements sharing a target node must fit its free capacity together.
    applicable = [entry for entry in assessed
                  if not entry['reasons'] and pods_new[entry['pod']]['mode'] == 'managed']
    relocated = {entry['pod'] for entry in applicable}
    used = {name: Resources() for name in nodes_new}
    for key, pod in pods_new.items():
        if key not in relocated:
            used[pod['node']] = used[pod['node']] + request(pod)
    placed, overflow = {}, {}
    for entry in applicable:
        pod_key, target = entry['pod'], entry['to_node']
        need = request(pods_new[pod_key])
        origin = placed.get(pod_key)
        if origin is not None:
            used[origin] = used[origin] - need
        free = node_capacity(nodes_new[target]) - used[target] - reserves.get(target, Resources())
        deficit = free.missing(need)
        if deficit:
            if origin is not None:
                used[origin] = used[origin] + need
            entry['reasons'].append(dict(code='resources', missing=deficit, shared=True))
            overflow.setdefault(target, []).append(need)
        else:
            used[target] = used[target] + need
            placed[pod_key] = target

    contention = []
    for target, needs in sorted(overflow.items()):
        limit = node_capacity(nodes_new[target]) - reserves.get(target, Resources())
        sharing = sorted(entry['pod'] for entry in applicable if entry['to_node'] == target)
        contention.append(dict(node=target, missing=limit.missing(used[target] + total(needs)),
                               moves=sharing))

    for entry in assessed:
        if entry['reasons']:
            entry['verdict'] = 'broken'
        elif entry['concerns']:
            entry['verdict'] = 'review'
        elif not entry['proof']:
            entry['proof'].append('落位前提未变，替身放置已按新快照重新证明')

    drained = sorted({node for wave in record['result']['waves'] if wave['status'] == 'completed'
                      for node in wave['nodes']})
    covered = {entry['pod'] for entry in assessed}
    gaps = []
    for node in drained:
        extra = sorted(key for key, pod in pods_new.items()
                       if pod['node'] == node and pod['mode'] == 'managed' and key not in covered)
        if extra:
            gaps.append(node)
            notes.append(f'节点 {node} 出现证据未覆盖的托管 Pod：{"、".join(extra)}')

    summary = {verdict: sum(entry['verdict'] == verdict for entry in assessed) for verdict in VERDICTS}
    if not assessed:
        notes.append('历史预演未产生落位记录，没有可继承的替身放置')
    if summary['broken']:
        status = 'broken'
    elif summary['review'] or gaps or not assessed:
        status = 'review'
    else:
        status = 'kept'
    return dict(evidence=record.get('id'), ruleset=inputs['ruleset'], pressure=pressure,
                status=status, summary=summary, notes=notes, moves=assessed, contention=contention)
