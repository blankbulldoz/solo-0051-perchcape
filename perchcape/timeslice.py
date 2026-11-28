"""把不同时间到达的观测片段装配成可证明的时间切片。

切片只采信两条可证明的时间事实：

* ``effective_from``（可由更早的证据回填）到 ``sampled_at``：对象版本确定生效的
  闭区间；
* ``sampled_at`` 到 ``observed_until``：该版本在每次采样中仍被见到的持续区间，
  缺失 ``observed_until`` 时该方向没有证据。

版本的可证明有效期是两者的并集，即 ``[effective_from, observed_until]``，右端为
``None`` 表示开放、没有失效证据。绝不把"最新版本"向过去外推，因此从未同时被证据
覆盖的条件不会被拼进同一张快照。同名对象 UID 变化识别为复建，复建两侧分别成切片，
中间没有证据的时间段只能形成候选。
"""
from . import snapshot as snapshot_module
from .canonical import fingerprint
from .errors import InputError
from .identity import scoped
from .observations import KINDS


def version_identity(kind, item):
    """同一对象的两个观测是否为同一版本（节点与 Pod 以 UID 判定实例代次）。"""
    if kind in ('nodes', 'pods'):
        return item['uid']
    return fingerprint(item)


def build_versions(fragments):
    """按对象归并片段，输出每个对象按生效起点排序的版本链。"""
    chains = {}
    for fragment in fragments:
        kind, key = fragment['kind'], fragment['key']
        chain = chains.setdefault((kind, key), [])
        identity = version_identity(kind, fragment['object'])
        match = next((entry for entry in chain if entry['identity'] == identity), None)
        if match is None:
            match = dict(identity=identity, object=fragment['object'],
                         start=fragment['effective_from'], end=fragment['observed_until'],
                         sources=[], samples=[])
            chain.append(match)
        else:
            match['start'] = min(match['start'], fragment['effective_from'])
            if fragment['observed_until'] is not None:
                match['end'] = max(match['end'] if match['end'] is not None else -1,
                                   fragment['observed_until'])
        match['samples'].append(fragment['sampled_at'])
        if fragment['source'] not in match['sources']:
            match['sources'].append(fragment['source'])
    for chain in chains.values():
        chain.sort(key=lambda entry: (entry['start'], entry['identity']))
        for entry in chain:
            entry['samples'] = sorted(set(entry['samples']))
            entry['sources'] = sorted(entry['sources'])
    return chains


class OverlapError(ValueError):
    def __init__(self, kind, key, earlier, later):
        super().__init__(
            f'{kind}/{key} 的两个版本在 [{later["start"]}, {earlier["end"]}] 同时被证明有效')
        self.detail = dict(kind=kind, key=key, start=later['start'], end=earlier['end'],
                           earlier=earlier['identity'], later=later['identity'])


def active_versions(chain, minute):
    """返回在 minute 时刻可证明有效的全部版本（正常至多一个，重叠即时间线矛盾）。

    切片采用半开区间 ``[start, end)``：版本在自身失效边界 ``end`` 那一刻仍可证明，
    但从下一切片起点开始即无证据，因此这里要求 ``minute < end``，避免把刚失效的旧
    实例误报为复建间隙内仍在采用的版本。
    """
    return [entry for entry in chain
            if entry['start'] <= minute and (entry['end'] is None or minute < entry['end'])]


def assert_timeline_consistent(chains):
    """同一对象的新版本生效时，任何旧版本必须已经失效，否则时间线矛盾。"""
    for (kind, key), chain in chains.items():
        ordered = sorted(chain, key=lambda entry: entry['start'])
        for earlier, later in zip(ordered, ordered[1:]):
            if earlier['end'] is None or later['start'] <= earlier['end']:
                raise OverlapError(kind, key, earlier, later)


def state_after(chains, boundary):
    """边界点之后的激活集合：失效版本在 end 那一刻仍有效，过了 end 才消失。"""
    return {(kind, key): tuple(entry['identity'] for entry in chain
                               if entry['start'] <= boundary
                               and (entry['end'] is None or boundary < entry['end']))
            for (kind, key), chain in chains.items()}


def partitions(chains):
    """以所有版本的生效/失效边界切分时间线，返回 [start, end) 形式的区段列表。

    版本区间是闭区间：在失效边界 ``end`` 那一刻旧版本仍有效，过了该点才消失。
    因此用每个边界"之后"的激活集合判断是否需要切段；没有任何版本覆盖的复建间隙
    也作为独立区段保留。最后一个区段右端为 None，表示只能证明起点、没有失效证据
    的开放时间线。
    """
    points = set()
    for chain in chains.values():
        for entry in chain:
            points.add(entry['start'])
            if entry['end'] is not None:
                points.add(entry['end'])
    ordered = sorted(points)
    result = []
    for index, start in enumerate(ordered):
        end = ordered[index + 1] if index + 1 < len(ordered) else None
        if end is not None and state_after(chains, start) == state_after(chains, end):
            continue
        result.append((start, end))
    return result


def provenance(kind, key, entry):
    return dict(kind=kind, key=key, version=entry['identity'],
                effective_from=entry['start'], observed_until=entry['end'],
                sampled_at=entry['samples'], sources=entry['sources'])


def detect_rebuilds(chains):
    rebuilds = []
    for (kind, key), chain in sorted(chains.items()):
        if kind not in ('nodes', 'pods') or len(chain) < 2:
            continue
        for earlier, later in zip(chain, chain[1:]):
            gap_start = earlier['end']
            gap_end = later['start']
            proven_gap = gap_start is not None and gap_end > gap_start
            if gap_start is None:
                note = '旧实例没有失效或末次观测证据，复建前的状态无法证明'
            elif proven_gap:
                note = '旧实例末次观测与新实例生效之间存在无证据间隙'
            else:
                note = '新实例在旧实例末次观测之后立即生效'
            rebuilds.append(dict(kind=kind, key=key,
                                 before=earlier['identity'], after=later['identity'],
                                 gap_start=gap_start, gap_end=gap_end,
                                 proven_gap=proven_gap, note=note))
    return rebuilds


def validate_slice(snapshot_data):
    try:
        snapshot_module.read(snapshot_data)
    except InputError as exc:
        return dict(valid=False, error=str(exc))
    return dict(valid=True)


def build_slice(start, end, grouped, rebuilds, chains):
    active = {kind: {} for kind in KINDS}
    evidence = []
    missing = []
    absent_kinds = []
    for kind in KINDS:
        if not grouped.get(kind):
            absent_kinds.append(kind)
            continue
        for key, chain in grouped[kind].items():
            versions = active_versions(chain, start)
            if not versions:
                missing.append(dict(kind=kind, key=key))
            else:
                entry = versions[0]
                active[kind][key] = entry
                evidence.append(provenance(kind, key, entry))

    open_versions = [item for item in evidence if item['observed_until'] is None]
    evidence.sort(key=lambda item: (item['kind'], item['key']))
    missing.sort(key=lambda item: (item['kind'], item['key']))
    related = [entry for entry in rebuilds
               if (entry['gap_start'] is None or entry['gap_start'] <= start)
               and entry['gap_end'] > start]
    related.sort(key=lambda item: (item['kind'], item['key']))
    coverage_complete = not missing and not absent_kinds
    snapshot_data = None
    validation = None
    if coverage_complete:
        snapshot_data = {'schema': 1, 'label': f'{start} 分钟时间切片'}
        for kind in KINDS:
            snapshot_data[kind] = sorted(
                (entry['object'] for entry in active[kind].values()),
                key=lambda item: item['name'] if kind == 'nodes' else scoped(item))
        validation = validate_slice(snapshot_data)

    reasons = []
    if absent_kinds:
        reasons.append(dict(code='incomplete_coverage',
                            detail=f'整类对象从未被观测到：{", ".join(sorted(absent_kinds))}，无法拼出完整快照',
                            objects=[dict(kind=kind, key=None) for kind in sorted(absent_kinds)]))
    if missing:
        kinds = sorted({item['kind'] for item in missing})
        reasons.append(dict(code='incomplete_coverage',
                            detail=f'缺少 {", ".join(kinds)} 类对象的同时性证据，无法拼出完整快照',
                            objects=missing))
    open_objects = sorted(f'{item["kind"]}/{item["key"]}' for item in open_versions)
    if open_versions and end is None:
        reasons.append(dict(
            code='open_ended_evidence',
            detail='以下版本只有生效证据、没有失效或末次观测证据；该切片右端开放，结论只在起点时刻可证明，不能向未来外推',
            objects=open_objects))
    elif open_versions:
        reasons.append(dict(
            code='open_ended_evidence',
            detail='以下版本没有失效或末次观测证据，但本切片右端由其他对象的边界限定，时间范围仍然闭合',
            objects=open_objects))
    for entry in related:
        reasons.append(dict(code='rebuild_gap',
                            detail=f'{entry["kind"]}/{entry["key"]} 已复建（{entry["before"]} → '
                                   f'{entry["after"]}），该时刻落在复建间隙，旧实例状态无证据',
                            objects=[f'{entry["kind"]}/{entry["key"]}']))
    if validation is not None and not validation['valid']:
        reasons.append(dict(code='reference_gap', detail=validation['error']))

    reliable = (coverage_complete and validation is not None and validation['valid']
                and not related)
    decision = ('可据此回到该时点复核并批准维护：所有对象版本在该时刻同时被证据覆盖，'
                '引用闭合且不跨复建间隙') if reliable else (
        '只能形成候选切片，暂不能据此批准维护：'
        + '；'.join(reason['detail'] for reason in reasons))
    result = dict(status='reliable' if reliable else 'candidate',
                  approvable=reliable, decision=decision,
                  range=dict(start=start, end=end, open_ended=end is None),
                  reasons=reasons, versions=evidence)
    if snapshot_data is not None:
        result['snapshot'] = dict(id=fingerprint(snapshot_data), data=snapshot_data,
                                  validation=validation)
    return result


def summarize(report):
    """给出整份观测集合的复核结论与两个代表性场景。"""
    reliable = [slice_ for slice_ in report['slices'] if slice_['status'] == 'reliable']
    candidates = [slice_ for slice_ in report['slices'] if slice_['status'] == 'candidate']

    def describe(slice_):
        if slice_ is None:
            return None
        return dict(range=slice_['range'], status=slice_['status'],
                    snapshot=slice_.get('snapshot', {}).get('id'),
                    decision=slice_['decision'], reasons=slice_['reasons'])

    return dict(reliable_count=len(reliable), candidate_count=len(candidates),
                reviewable=dict(reliable=describe(reliable[0]) if reliable else None,
                                candidate=describe(candidates[0]) if candidates else None))


def assemble(bundle):
    """装配观测集合，输出带证据状态的时间切片。"""
    chains = build_versions(bundle['fragments'])
    assert_timeline_consistent(chains)
    grouped = {}
    for (kind, key), chain in chains.items():
        grouped.setdefault(kind, {})[key] = chain
    rebuilds = detect_rebuilds(chains)
    slices = [build_slice(start, end, grouped, rebuilds, chains)
              for start, end in partitions(chains)]
    report = dict(label=bundle['label'], slices=slices, rebuilds=rebuilds,
                  fragment_count=len(bundle['fragments']))
    report['summary'] = summarize(report)
    return report
