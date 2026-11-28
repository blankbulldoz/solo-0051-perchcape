"""预热计划生成：先定替身落点，再在准备窗口内安排预拉。

优化次序（满足原定窗口为先）：
1. 仅给真正承接替身的节点预热——预热到其他空闲节点对卷区受限的替身无效。
2. 先减少跨区拉取流量：层在区内已存在时只做区内拉取，已在本节点时零成本。
3. 再减少准备耗时：按跨区流量与截止时间贪心串行排布，复用区带宽队列。
"""
from .errors import PullBlockedError
from .preheat import ImageState
from .preheat_engine import run


def _landings(snapshot, waves, stress, facts, size_of):
    """用不预热的确定性落位取得 (镜像, 承接节点, 波次分钟) 清单。

    基线即便被预算阻断，已完成波次的落位仍可用于安排预热。
    """
    baseline = run(snapshot, waves, stress, facts, size_of=size_of)
    landings = []
    for wave in baseline['waves']:
        for move in wave.get('moves', []):
            landings.append(dict(pod=move['pod'], image=move['image'], node=move['to_node'],
                                 wave_minute=wave['minute'], wave=wave['index']))
    return landings, baseline


def _job_bytes(state, image, node, size_of):
    zone = state.node_zone[node]
    local_missing, cross_missing = state.missing_split(image, node, zone)
    return (sum(size_of[layer] for layer in local_missing),
            sum(size_of[layer] for layer in cross_missing), local_missing, cross_missing)


def _skip(job, code, local_bytes, cross_bytes, deadline, zone, finish_minute=None):
    return dict(node=job['node'], image=job['image'], wave=job['wave'], pod=job['pod'],
                reason=code, zone=zone, local_bytes=local_bytes, cross_bytes=cross_bytes,
                deadline_minute=deadline, finish_minute=finish_minute)


def plan(snapshot, waves, stress, facts):
    size_of = {layer['name']: layer['size'] for layer in facts['layers']}
    landings, baseline = _landings(snapshot, waves, stress, facts, size_of)
    if not landings:
        return _infeasible(baseline, snapshot)

    windows, throughput = facts['windows'], facts['throughput']
    unique = {}
    for landing in landings:
        # 同节点同镜像的第二次准备几乎零成本，无需重复预热。
        unique.setdefault((landing['image'], landing['node']), landing)

    prep = ImageState.from_snapshot(snapshot, stress['offline'], facts)
    schedule, skipped = [], []

    def urgency(job):
        _, cross, _, _ = _job_bytes(prep, job['image'], job['node'], size_of)
        return (job['wave_minute'], -cross, job['node'], job['image'])

    for job in sorted(unique.values(), key=urgency):
        node, image = job['node'], job['image']
        local_bytes, cross_bytes, local_layers, cross_layers = _job_bytes(
            prep, image, node, size_of)
        # 准备窗口发生在维护窗口之前，独立于波次时钟。
        deadline = windows[node]
        zone = prep.node_zone[node]
        if not local_layers and not cross_layers:
            schedule.append(dict(node=node, image=image, wave=job['wave'], pod=job['pod'],
                                 reason='cached', local_bytes=0, cross_bytes=0,
                                 begin_minute=0, finish_minute=0, deadline_minute=deadline,
                                 local_layers=[], cross_layers=[]))
            continue
        if throughput[zone]['local'] <= 0 and local_layers:
            skipped.append(_skip(job, 'no_local_throughput', local_bytes, cross_bytes, deadline, zone))
            continue
        if throughput[zone]['cross'] <= 0 and cross_layers:
            skipped.append(_skip(job, 'no_cross_throughput', local_bytes, cross_bytes, deadline, zone))
            continue
        # 先在区队列上试算完成时间；超出窗口则回滚，不把半成品层留给后续任务。
        saved_layers = set(prep.node_layers[node])
        saved_clocks = (dict(prep.pipes.local_clock), dict(prep.pipes.cross_clock),
                        prep.pipes.local_bytes, prep.pipes.cross_bytes,
                        dict(prep.pipes.local_by_zone), dict(prep.pipes.cross_by_zone))
        log = []
        try:
            finish = prep.pull(image, node, 0, size_of, log)
        except PullBlockedError as exc:
            prep.node_layers[node] = saved_layers
            (prep.pipes.local_clock, prep.pipes.cross_clock, prep.pipes.local_bytes,
             prep.pipes.cross_bytes, prep.pipes.local_by_zone, prep.pipes.cross_by_zone) = saved_clocks
            skipped.append(_skip(job, exc.detail['code'], local_bytes, cross_bytes, deadline, zone))
            continue
        if finish > deadline:
            prep.node_layers[node] = saved_layers
            prep.pipes.local_clock, prep.pipes.cross_clock, prep.pipes.local_bytes, \
                prep.pipes.cross_bytes, prep.pipes.local_by_zone, prep.pipes.cross_by_zone = saved_clocks
            skipped.append(_skip(job, 'window_exceeded', local_bytes, cross_bytes, deadline, zone,
                                 finish_minute=round(finish, 6)))
            continue
        schedule.append(dict(node=node, image=image, wave=job['wave'], pod=job['pod'],
                             reason='prepull', local_bytes=local_bytes, cross_bytes=cross_bytes,
                             begin_minute=round(min((e['begin_minute'] for e in log), default=0), 6),
                             finish_minute=round(finish, 6), deadline_minute=deadline,
                             local_layers=local_layers, cross_layers=cross_layers))

    preloaded = {node: set(layers) for node, layers in prep.node_layers.items()}
    prep_totals = dict(cross=prep.pipes.cross_bytes, local=prep.pipes.local_bytes,
                       cross_by_zone=dict(prep.pipes.cross_by_zone),
                       local_by_zone=dict(prep.pipes.local_by_zone))
    preheated = run(snapshot, waves, stress, facts, size_of=size_of, preloaded=preloaded)
    return _report(snapshot, baseline, preheated, schedule, skipped, prep_totals)


def _infeasible(baseline, snapshot):
    blocker = next((wave['blocker'] for wave in baseline['waves'] if wave['status'] == 'blocked'), None)
    return dict(status='infeasible', ruleset=snapshot.id, blocker=blocker,
                baseline=_summary(baseline), preheat=None, schedule=[], skipped=[],
                recommendations=_blocker_evidence(blocker))


def _report(snapshot, baseline, preheated, schedule, skipped, prep_totals):
    base_summary, heat_summary = _summary(baseline), _summary(preheated)
    window_ok = (preheated['status'] == 'completed' and not skipped
                 and all(item['finish_minute'] <= item['deadline_minute'] for item in schedule))
    # 全周期流量 = 准备窗口预拉 + 维护窗口运行时拉取。
    full_cross_base = baseline['cross_bytes']
    full_cross_heat = prep_totals['cross'] + preheated['cross_bytes']
    full_local_base = baseline['local_bytes']
    full_local_heat = prep_totals['local'] + preheated['local_bytes']
    return dict(
        status='ready' if window_ok else 'at_risk',
        ruleset=snapshot.id,
        window_met=window_ok,
        schedule=schedule,
        skipped=skipped,
        baseline=base_summary,
        preheat=heat_summary,
        traffic=dict(
            # 维护窗口内（运行时）流量：预热把这部分尽量挪到准备窗口。
            runtime_baseline_cross_mib=baseline['cross_bytes'],
            runtime_preheat_cross_mib=preheated['cross_bytes'],
            runtime_cross_avoided_mib=baseline['cross_bytes'] - preheated['cross_bytes'],
            runtime_baseline_local_mib=baseline['local_bytes'],
            runtime_preheat_local_mib=preheated['local_bytes'],
            runtime_local_avoided_mib=baseline['local_bytes'] - preheated['local_bytes'],
            # 准备窗口内的预拉流量。
            prep_cross_mib=prep_totals['cross'], prep_local_mib=prep_totals['local'],
            # 全周期对比：层共享使预热方案整体跨区流量也下降。
            lifecycle_baseline_cross_mib=full_cross_base,
            lifecycle_preheat_cross_mib=full_cross_heat,
            lifecycle_cross_saved_mib=full_cross_base - full_cross_heat,
            lifecycle_baseline_local_mib=full_local_base,
            lifecycle_preheat_local_mib=full_local_heat,
            lifecycle_local_saved_mib=full_local_base - full_local_heat,
            cross_by_zone=dict(baseline=baseline['cross_by_zone'],
                               prep=prep_totals['cross_by_zone'],
                               runtime_preheat=preheated['cross_by_zone'])),
        timing=dict(
            baseline_end_minute=baseline['end_minute'],
            preheat_end_minute=preheated['end_minute'],
            minutes_saved=round(baseline['end_minute'] - preheated['end_minute'], 6)),
        recommendations=_evidence(skipped))


def _summary(result):
    return dict(status=result['status'], end_minute=result['end_minute'],
                cross_mib=result['cross_bytes'], local_mib=result['local_bytes'],
                cross_by_zone=result['cross_by_zone'], local_by_zone=result['local_by_zone'],
                waves=[dict(index=w['index'], status=w['status'], minute=w['minute'],
                            blocker=w['blocker'],
                            moves=[dict(pod=m['pod'], to_node=m['to_node'], image=m['image'],
                                        ready_at=m['ready_at']) for m in w.get('moves', [])],
                            ready_events=[m['ready_at'] for m in w.get('moves', [])])
                       for w in result['waves']],
                pull_log=result['pull_log'])


def _evidence(skipped):
    rows = []
    for item in skipped:
        rows.append(dict(pod=item['pod'], node=item['node'], image=item['image'], code=item['reason'],
                         cross_bytes=item['cross_bytes'], local_bytes=item['local_bytes'],
                         deadline_minute=item['deadline_minute'],
                         finish_minute=item.get('finish_minute'),
                         message=_message(item)))
    rows.sort(key=lambda row: (-row['cross_bytes'], row['node']))
    return rows


def _message(item):
    zone = item['zone']
    if item['reason'] == 'window_exceeded':
        return (f"节点 {item['node']} 准备窗口仅 {item['deadline_minute']} 分钟，"
                f"预计 {round(item['finish_minute'], 2)} 分钟才完成；追加准备窗口或跨区带宽收益最大")
    if item['reason'] == 'no_cross_throughput':
        return (f"区 {zone} 跨区吞吐为 0，镜像 {item['image']} 的层无法进入该区；"
                "放开跨区带宽或先在区内补一份缓存最值得追加")
    if item['reason'] == 'no_local_throughput':
        return f"区 {zone} 区内吞吐为 0，层无法在区内节点间分发，需放开区内带宽"
    return item['reason']


def _blocker_evidence(blocker):
    if not blocker:
        return []
    code = blocker['code']
    if code in ('no_cross_throughput', 'no_local_throughput'):
        kind = '跨区' if code == 'no_cross_throughput' else '区内'
        message = (f"区 {blocker.get('zone')} {kind}吞吐为 0，{blocker.get('pod')} 的镜像 "
                   f"{blocker.get('image')} 缺层 {', '.join(blocker.get('layers', []))}；"
                   f"放开{kind}带宽或先在区内补一份缓存，是最值得追加的准备")
    else:
        message = '落位或预算在预热前已阻断，先解除该阻断再谈镜像预热'
    return [dict(pod=blocker.get('pod'), node=blocker.get('node'), image=blocker.get('image'),
                 code=code, cross_bytes=0, local_bytes=0, deadline_minute=None, finish_minute=None,
                 message=message)]
