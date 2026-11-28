"""可披露范围受控的离线脱敏资料包。

脱敏包面向没有集群身份的外部支持团队：节点、Pod 等对象可以换名，但调度所依赖的
关系必须原样保留——选择器键值的相等关系、卷允许区与节点区的对应、污点与容忍的配对、
容量与预算数值，以及确定性落位所依赖的稳定顺序结构。

披露范围：

* ``full``     完整披露，仅封装资料，不替换任何名称，用于审批对照基线。
* ``standard`` 标准脱敏，替换身份类信息（名称、命名空间、UID、快照标记），
                区域、标签键值、污点等拓扑语义保留原文。
* ``minimum``  最小披露，在 standard 基础上对区域、标签/选择器键值、污点做按相等类
                分配的令牌化；同一原值始终得到同一令牌，跨实体共享同一键空间，
                因此选择器匹配、卷区硬条件与稳定排序的输入关系不变。

命名空间限定的对象（Pod、工作负载、卷、预算）始终按 ``(命名空间, 名称)`` 分配别名，
两个命名空间中的同名对象必然得到不同别名，避免撤离时错连到另一命名空间的卷。
"""
from copy import deepcopy

from . import RULESET, rehearsal, scenario, snapshot
from .canonical import encode, fingerprint
from .errors import InputError
from .fields import obj, text
from .identity import scoped
from .inspection import inspect

PACKAGE_FORMAT = 'perchcape-redaction-1'
PROFILES = ('full', 'standard', 'minimum')
SCOPED_KINDS = ('workloads', 'pods', 'volumes', 'budgets')
# 每一行描述一类信息：它证明什么、丢失后破坏什么、各范围如何处理。
NECESSITY = (
    dict(field='identity_names', title='对象与命名空间名称（节点/Pod/工作负载/卷/预算/命名空间）',
         identifies=True, needed_for=('candidates', 'budget', 'placement'),
         relation='所有引用必须随别名一致改写；命名空间限定对象按 (命名空间, 名称) 分配别名',
         risk='引用不一致会使快照无法通过受理校验；同名卷在不同命名空间共用别名会错连到另一块卷',
         profiles=dict(full='retain', standard='alias', minimum='alias')),
    dict(field='uids', title='采样 UID', identifies=True, needed_for=(),
         relation='仅描述对象实例，不参与调度；替换后保持全局唯一即可',
         risk='UID 本身不支撑任何阻断结论，重复 UID 会被快照受理拒绝',
         profiles=dict(full='retain', standard='alias', minimum='alias')),
    dict(field='snapshot_label', title='快照自由文本标记', identifies=True, needed_for=(),
         relation='与计算无关，仅用于人工辨认',
         risk='可能携带集群或业务命名线索',
         profiles=dict(full='retain', standard='alias', minimum='alias')),
    dict(field='zones', title='节点区与卷允许区', identifies=False, needed_for=('candidates', 'placement'),
         relation='节点 zone 与卷 zones 必须共享同一相等类：原值一起保留，或一起令牌化为同一令牌',
         risk='卷区是落位硬条件，破坏相等关系会让 volume_zone 候选原因与落位结论改变',
         profiles=dict(full='retain', standard='retain', minimum='token')),
    dict(field='selector_tokens', title='标签与选择器键值（节点标签、Pod 标签、node_selector、预算选择器）',
         identifies=False, needed_for=('candidates', 'budget'),
         relation='键空间与值空间各自全局共享相等类，节点/Pod/预算各处的同一原值得到同一令牌',
         risk='选择器依赖键值相等，配对关系一旦错位，候选集合与预算选中的 Pod 集合都会改变',
         profiles=dict(full='retain', standard='retain', minimum='token')),
    dict(field='taints', title='节点污点与 Pod 容忍项', identifies=False, needed_for=('candidates',),
         relation='node.taints 与 pod.tolerations 共享同一相等类',
         risk='配对关系错位会改变污点候选原因与可行节点集合',
         profiles=dict(full='retain', standard='retain', minimum='token')),
    dict(field='resources', title='容量、请求与预留数值（cpu/memory/slots）', identifies=False,
         needed_for=('candidates', 'placement'),
         relation='任何披露范围都保留原值，不做缩放或取整',
         risk='资源余量是 resources 候选原因与 no_placement 结论的直接证据，改值即改结论',
         profiles=dict(full='retain', standard='retain', minimum='retain')),
    dict(field='budget_numbers', title='预算阈值、期望副本、就绪状态与回暖/等待分钟', identifies=False,
         needed_for=('budget', 'placement'),
         relation='任何披露范围都保留原值与百分比形式',
         risk='预算分子分母、回暖时序决定 budget 阻断与波次可执行性，改值即改结论',
         profiles=dict(full='retain', standard='retain', minimum='retain')),
    dict(field='modes', title='模式与开关枚举（mode/ready/schedulable）', identifies=False,
         needed_for=('candidates', 'budget', 'placement'),
         relation='任何披露范围都保留原枚举与布尔值',
         risk='managed/daemon/pinned、就绪与可调度状态直接决定撤离候选与预算分子',
         profiles=dict(full='retain', standard='retain', minimum='retain')),
    dict(field='topology_refs', title='拓扑引用（pod.node、owner、volumes、波次目标、压力变体）',
         identifies=False, needed_for=('candidates', 'budget', 'placement'),
         relation='引用随别名表一致改写，改写后重新通过快照引用与重复身份校验',
         risk='引用与对象定义脱节会使资料无法复算，或把 Pod 关联到错误的卷与节点',
         profiles=dict(full='retain', standard='rewrite', minimum='rewrite')),
    dict(field='ordering', title='稳定落位顺序结构（约束排序、资源偏好与名称决胜）', identifies=False,
         needed_for=('placement',),
         relation='保留全部排序键的相对关系；名称决胜键虽换名，但确定性总顺序保持一一对应',
         risk='落位策略依赖确定性排序，验证必须逐跳复核替身落点与 no_placement 的 attempted 序列',
         profiles=dict(full='retain', standard='verify', minimum='verify')),
)


def read_profile(raw):
    data = obj(raw, '脱敏请求')
    profile = text(data.get('profile'), '披露范围')
    if profile not in PROFILES:
        raise InputError(f'披露范围必须是 {", ".join(PROFILES)}')
    rehearsal_id = text(data.get('rehearsal'), '预演档案标识')
    if len(rehearsal_id) != 64 or not rehearsal_id.isascii() or not all(c in '0123456789abcdef' for c in rehearsal_id):
        raise InputError('预演档案标识必须为 64 位十六进制摘要')
    return rehearsal_id, profile


def _tokens(values, prefix):
    return {value: f'{prefix}-{index}' for index, value in enumerate(sorted(set(values)), start=1)}


def _identity_map(values):
    return {value: value for value in sorted(set(values))}


def build_aliases(data, profile):
    """根据披露范围构造确定性别名表。"""
    if profile not in PROFILES:
        raise InputError(f'未知披露范围 {profile}')
    namespaces = sorted({item['namespace'] for kind in SCOPED_KINDS for item in data[kind]})
    aliases = dict(profile=profile,
                   namespaces=_tokens(namespaces, 'ns'),
                   nodes=_tokens((node['name'] for node in data['nodes']), 'node'),
                   scoped={kind: {} for kind in SCOPED_KINDS},
                   zones={}, label_keys={}, label_values={}, taints={}, uids={})
    counters = {kind: 0 for kind in SCOPED_KINDS}
    prefixes = dict(workloads='wl', pods='pod', volumes='vol', budgets='pdb')
    for kind in SCOPED_KINDS:
        for item in sorted(data[kind], key=scoped):
            counters[kind] += 1
            aliases['scoped'][kind][scoped(item)] = (item['name'] if profile == 'full'
                                                      else f'{prefixes[kind]}-{counters[kind]}')
    if profile == 'full':
        aliases['namespaces'] = _identity_map(namespaces)
        aliases['nodes'] = _identity_map(node['name'] for node in data['nodes'])

    zones = [node['zone'] for node in data['nodes']]
    zones += [zone for volume in data['volumes'] for zone in volume['zones']]
    label_keys, label_values, taints = set(), set(), set()
    for node in data['nodes']:
        label_keys.update(node['labels'].keys())
        label_values.update(node['labels'].values())
        taints.update(node['taints'])
    for pod in data['pods']:
        label_keys.update(pod['labels'].keys())
        label_values.update(pod['labels'].values())
        label_keys.update(pod['node_selector'].keys())
        label_values.update(pod['node_selector'].values())
        taints.update(pod['tolerations'])
    for budget in data['budgets']:
        label_keys.update(budget['selector'].keys())
        label_values.update(budget['selector'].values())
    if profile == 'minimum':
        aliases['zones'] = _tokens(zones, 'zone')
        aliases['label_keys'] = _tokens(label_keys, 'lk')
        aliases['label_values'] = _tokens(label_values, 'lv')
        aliases['taints'] = _tokens(taints, 'tt')
    else:
        aliases['zones'] = _identity_map(zones)
        aliases['label_keys'] = _identity_map(label_keys)
        aliases['label_values'] = _identity_map(label_values)
        aliases['taints'] = _identity_map(taints)

    uid_prefix = dict(nodes='node-uid', pods='pod-uid')
    for kind, source in (('nodes', data['nodes']), ('pods', data['pods'])):
        if profile == 'full':
            aliases['uids'].update({item['uid']: item['uid'] for item in source})
        else:
            aliases['uids'].update({item['uid']: f'{uid_prefix[kind]}-{index}'
                                    for index, item in enumerate(sorted(source, key=lambda x: x['uid']), start=1)})
    _assert_scoped_distinct(aliases)
    return aliases


def _assert_scoped_distinct(aliases):
    """换名范围中，别名不得跨越命名空间（防卷错连的内建防护）。

    full 范围不换名，跨命名空间同名是输入中的真实情况，命名空间限定本身保证引用唯一。
    """
    if aliases['profile'] == 'full':
        return
    for kind, table in aliases['scoped'].items():
        alias_namespaces = {}
        for key, alias in table.items():
            namespace = key.partition('/')[0]
            alias_namespaces.setdefault(alias, set()).add(namespace)
        shared = next((alias for alias, spaces in alias_namespaces.items() if len(spaces) > 1), None)
        if shared is not None:
            raise InputError(f'{kind} 的别名 {shared} 跨越了多个命名空间')


def _map_label(mapping, aliases, key_table, value_table):
    return {key_table[key]: value_table[value] for key, value in mapping.items()}


def redact_snapshot(data, aliases):
    profile = aliases['profile']
    result = dict(schema=data['schema'],
                  label=data['label'] if profile == 'full' else f'redacted-snapshot-{profile}')
    ns_map, node_map = aliases['namespaces'], aliases['nodes']
    zone_map, key_map, value_map, taint_map = (aliases['zones'], aliases['label_keys'],
                                               aliases['label_values'], aliases['taints'])

    def scope(item):
        return ns_map[item['namespace']]

    def scoped_name(kind, item):
        return aliases['scoped'][kind][scoped(item)]

    result['nodes'] = [dict(
        name=node_map[node['name']],
        uid=node['uid'] if profile == 'full' else aliases['uids'][node['uid']],
        zone=zone_map[node['zone']],
        capacity=deepcopy(node['capacity']),
        labels=_map_label(node['labels'], aliases, key_map, value_map),
        taints=sorted(taint_map[value] for value in node['taints']),
        schedulable=node['schedulable']) for node in data['nodes']]
    result['workloads'] = [dict(namespace=scope(item), name=scoped_name('workloads', item),
                                desired=item['desired'], warmup=item['warmup'])
                           for item in data['workloads']]
    result['volumes'] = [dict(namespace=scope(item), name=scoped_name('volumes', item),
                              zones=sorted(zone_map[zone] for zone in item['zones']))
                         for item in data['volumes']]
    result['budgets'] = []
    for item in data['budgets']:
        bound_key = 'min_available' if 'min_available' in item else 'max_unavailable'
        result['budgets'].append(dict(namespace=scope(item), name=scoped_name('budgets', item),
                                      selector=_map_label(item['selector'], aliases, key_map, value_map),
                                      **{bound_key: item[bound_key]}))
    result['pods'] = []
    for pod in data['pods']:
        volume_aliases = [aliases['scoped']['volumes'][f'{pod["namespace"]}/{name}']
                          for name in pod['volumes']]
        result['pods'].append(dict(
            namespace=scope(pod),
            name=scoped_name('pods', pod),
            uid=pod['uid'] if profile == 'full' else aliases['uids'][pod['uid']],
            node=node_map[pod['node']],
            owner=(aliases['scoped']['workloads'][f'{pod["namespace"]}/{pod["owner"]}']
                   if pod['owner'] is not None else None),
            mode=pod['mode'], ready=pod['ready'], request=deepcopy(pod['request']),
            labels=_map_label(pod['labels'], aliases, key_map, value_map),
            node_selector=_map_label(pod['node_selector'], aliases, key_map, value_map),
            tolerations=sorted(taint_map[value] for value in pod['tolerations']),
            volumes=sorted(volume_aliases)))
    # 归一化受理：重复身份、UID 与引用完整性在脱敏后必须仍然合法。
    return snapshot.read(result).data


def _translate_reasons(reasons, aliases, namespace):
    translated = []
    for reason in reasons:
        new = dict(reason)
        if reason['code'] == 'node_selector':
            new['required'] = {aliases['label_keys'][k]: aliases['label_values'][v]
                               for k, v in reason['required'].items()}
        elif reason['code'] == 'taints':
            new['values'] = [aliases['taints'][value] for value in reason['values']]
        elif reason['code'] == 'volume_zone':
            new['zone'] = aliases['zones'][reason['zone']]
            new['volumes'] = [aliases['scoped']['volumes'][f'{namespace}/{name}']
                              for name in reason['volumes']]
        translated.append(new)
    return translated


def _translate_candidates(rows, aliases, namespace):
    result = []
    for row in rows:
        result.append(dict(node=aliases['nodes'][row['node']], eligible=row['eligible'],
                           reasons=_translate_reasons(row['reasons'], aliases, namespace)))
    return result


def _translate_blocker(blocker, aliases):
    if not blocker:
        return None
    new = dict(blocker)
    code = blocker['code']
    if code == 'target_offline':
        new['nodes'] = [aliases['nodes'][name] for name in blocker['nodes']]
    elif code == 'pinned_pod':
        new['pods'] = [_translate_scoped(key, aliases, 'pods') for key in blocker['pods']]
    elif code == 'budget':
        new['budgets'] = [_translate_scoped(key, aliases, 'budgets') for key in blocker['budgets']]
    elif code == 'no_placement':
        namespace = blocker['pod'].partition('/')[0]
        new['pod'] = _translate_scoped(blocker['pod'], aliases, 'pods')
        new['candidates'] = _translate_candidates(blocker['candidates'], aliases, namespace)
        new['attempted'] = [_translate_move(move, aliases) for move in blocker['attempted']]
    return new


def _translate_scoped(key, aliases, kind):
    namespace, _, name = key.partition('/')
    return f'{aliases["namespaces"][namespace]}/{aliases["scoped"][kind][key]}'


def _translate_move(move, aliases):
    return dict(pod=_translate_scoped(move['pod'], aliases, 'pods'),
                from_node=aliases['nodes'][move['from_node']],
                to_node=aliases['nodes'][move['to_node']],
                generation=move['generation'], ready_at=move['ready_at'])


def _translate_budget_rows(rows, aliases):
    result = []
    for row in rows:
        result.append(dict(budget=_translate_scoped(row['budget'], aliases, 'budgets'),
                           desired=row['desired'], minimum=row['minimum'], ready=row['ready'],
                           after=row['after'],
                           lost=[_translate_scoped(key, aliases, 'pods') for key in row['lost']],
                           affected=[_translate_scoped(key, aliases, 'pods') for key in row['affected']],
                           allowed=row['allowed']))
    return result


def _translate_events(events, aliases):
    return [dict(pod=_translate_scoped(event['pod'], aliases, 'pods'),
                 node=aliases['nodes'][event['node']], minute=event['minute']) for event in events]


def translate_result(result, aliases):
    """把原结论中的全部身份字符串按别名表改写，数值与结构保持不动。"""
    waves = []
    for wave in result['waves']:
        new = dict(index=wave['index'], status=wave['status'],
                   nodes=[aliases['nodes'][name] for name in wave['nodes']], wait=wave['wait'],
                   minute=wave['minute'])
        if wave['status'] == 'skipped':
            waves.append(new)
            continue
        new.update(recovered=_translate_events(wave['recovered'], aliases),
                   moves=[_translate_move(move, aliases) for move in wave['moves']],
                   retained=[_translate_scoped(key, aliases, 'pods') for key in wave['retained']],
                   budgets=_translate_budget_rows(wave['budgets'], aliases),
                   blocker=_translate_blocker(wave['blocker'], aliases))
        if 'pending' in wave:
            new['pending'] = _translate_events(wave['pending'], aliases)
        waves.append(new)
    return dict(ruleset=result['ruleset'], status=result['status'], waves=waves,
                drained=[aliases['nodes'][name] for name in result['drained']],
                end_minute=result['end_minute'],
                pending=_translate_events(result['pending'], aliases),
                availability=_translate_budget_rows(result['availability'], aliases))


def translate_inputs(inputs, aliases):
    pressure = inputs['pressure']
    reserves = {aliases['nodes'][name]: amounts for name, amounts in pressure['reserves'].items()}
    return dict(snapshot=None,  # 由调用方填入脱敏快照指纹
                waves=[dict(nodes=[aliases['nodes'][name] for name in wave['nodes']], wait=wave['wait'])
                       for wave in inputs['waves']],
                pressure=dict(offline=[aliases['nodes'][name] for name in pressure['offline']],
                              reserves=reserves),
                ruleset=inputs['ruleset'])


def _candidate_digest(snap, pressure):
    """每个托管 Pod 的逐节点候选资格与原因码，作为候选集合一致性的可比证据。"""
    state_pods = snap.by('pods')
    checks = []
    for key in sorted(state_pods):
        pod = state_pods[key]
        if pod['mode'] != 'managed':
            continue
        report = inspect(snap, pressure, key)
        checks.append(dict(
            pod=key,
            candidates=[dict(node=row['node'], eligible=row['eligible'],
                             reason_codes=sorted(reason['code'] for reason in row['reasons']))
                        for row in report['candidates']]))
    return checks


def _canonical_candidate_checks(checks, pod_index, node_index):
    """把候选证据归一化为与名称无关的序号关系，供脱敏前后直接比较。

    ``pod_index`` / ``node_index`` 把证据中的名称映射到稳定序号；
    返回 ``{Pod 序号: {节点序号: [eligible, [原因码]]}}``，全部使用 JSON 原生类型，
    因此序列化往返后比较结果不变。
    """
    canonical = {}
    for row in checks:
        nodes = {}
        for candidate in row['candidates']:
            nodes[node_index[candidate['node']]] = [candidate['eligible'],
                                                    list(candidate['reason_codes'])]
        canonical[pod_index[row['pod']]] = dict(sorted(nodes.items()))
    return dict(sorted(canonical.items()))


def _leak_scan(redacted, aliases):
    """该范围要求替换的原始值不得以完整 JSON 字符串残留在脱敏资料中。

    标签键值、区域、污点在 standard/full 范围属于刻意保留的拓扑语义，不参与泄漏判定；
    即使它们恰好与对象短名重名（如标签值与工作负载同名），也不算身份泄漏。
    """
    profile = aliases['profile']
    if profile == 'full':
        return []
    blob = encode(redacted).decode('utf-8')
    sensitive = list(aliases['nodes'].keys()) + list(aliases['namespaces'].keys())
    for table in aliases['scoped'].values():
        sensitive += (key.partition('/')[2] for key in table)
    sensitive += aliases['uids'].keys()
    retained_values = set()
    if profile == 'standard':
        retained_values |= set(aliases['zones']) | set(aliases['label_keys'])
        retained_values |= set(aliases['label_values']) | set(aliases['taints'])
    return sorted({value for value in sensitive
                   if f'"{value}"' in blob and value not in retained_values})


def build_bundle(archive, rehearsal_id, profile):
    """在持有原始档案的一侧生成离线脱敏资料包。"""
    record = archive.get(rehearsal_id)
    source_snapshot = archive.input(record['inputs']['snapshot'])
    aliases = build_aliases(source_snapshot.data, profile)
    redacted_snapshot = redact_snapshot(source_snapshot.data, aliases)
    redacted = snapshot.read(redacted_snapshot)
    redacted_result = translate_result(record['result'], aliases)
    redacted_inputs = translate_inputs(record['inputs'], aliases)
    redacted_inputs['snapshot'] = redacted.id
    redacted_evidence = dict(inputs=redacted_inputs, result=redacted_result)

    # 导出侧独立复算脱敏资料，并逐类比对原结论。
    stress = scenario.pressure(redacted_inputs['pressure'], redacted)
    replayed = rehearsal.simulate(redacted, redacted_inputs['waves'], stress)
    candidate_checks = _candidate_digest(redacted, redacted_inputs['pressure'])
    source_checks = _candidate_digest(source_snapshot, record['inputs']['pressure'])
    # 序号口径统一为全量 Pod 的排序位置（含 daemon/pinned），与离线验证侧一致。
    source_pod_order = sorted(source_snapshot.by('pods'))
    source_node_order = sorted(source_snapshot.by('nodes'))
    source_pod_index = {key: index for index, key in enumerate(source_pod_order)}
    source_node_index = {name: index for index, name in enumerate(source_node_order)}
    # 脱敏侧的别名序号与原始侧排序序号同源（build_aliases 按同一排序编号）。
    redacted_pod_index = {f'{aliases["namespaces"][key.partition("/")[0]]}/'
                          f'{aliases["scoped"]["pods"][key]}': index
                          for index, key in enumerate(source_pod_order)}
    redacted_node_index = {aliases['nodes'][name]: index
                           for index, name in enumerate(source_node_order)}
    canonical_source = _canonical_candidate_checks(source_checks, source_pod_index, source_node_index)
    canonical_redacted = _canonical_candidate_checks(candidate_checks, redacted_pod_index,
                                                     redacted_node_index)
    candidates_match = canonical_source == canonical_redacted
    verification = dict(
        replay_matches=replayed == redacted_result,
        candidates_match=candidates_match,
        conclusion=dict(status=redacted_result['status'],
                        wave_statuses=[wave['status'] for wave in redacted_result['waves']],
                        blocker_codes=[wave['blocker']['code'] if wave['blocker'] else None
                                       for wave in redacted_result['waves']],
                        move_sequence=[(move['pod'], move['from_node'], move['to_node'])
                                       for wave in redacted_result['waves'] for move in wave['moves']]),
        candidate_checks=candidate_checks,
        source_candidate_checks=source_checks,
        canonical_candidate_checks=canonical_redacted,
        budget_rows=redacted_result['availability'],
        leaks=_leak_scan(dict(snapshot=redacted_snapshot, evidence=redacted_evidence), aliases))
    if not candidates_match:
        raise InputError('脱敏前后候选集合关系不一致，拒绝导出该资料包')
    bundle = dict(
        package=PACKAGE_FORMAT, profile=profile,
        created_from=dict(rehearsal=rehearsal_id, snapshot=record['inputs']['snapshot'],
                          ruleset=record['inputs']['ruleset']),
        fingerprints=dict(source_snapshot=record['inputs']['snapshot'],
                          source_evidence=fingerprint(record),
                          redacted_snapshot=redacted.id,
                          redacted_evidence=fingerprint(redacted_evidence)),
        aliases=aliases, necessity=list(NECESSITY),
        redacted=dict(snapshot=redacted_snapshot, evidence=redacted_evidence),
        verification=verification)
    return bundle


def verify_bundle(raw):
    """在离线一侧核验资料包是否仍足以证明原结论，不访问任何本地档案。"""
    data = obj(raw, '脱敏资料包')
    checks = []

    def check(name, ok, detail):
        checks.append(dict(check=name, ok=bool(ok), detail=detail))
        return ok

    ok = check('package_format', data.get('package') == PACKAGE_FORMAT, data.get('package'))
    profile = text(data.get('profile'), '披露范围')
    ok = check('known_profile', profile in PROFILES, profile) and ok
    aliases = obj(data.get('aliases'), '别名表')
    try:
        _assert_scoped_distinct(aliases)
        scoped_ok = True
    except InputError as exc:
        scoped_ok = False
    ok = check('scoped_aliases_distinct', scoped_ok, '跨命名空间同名对象别名互不相同') and ok

    redacted = obj(data.get('redacted'), '脱敏资料')
    try:
        snap = snapshot.read(obj(redacted.get('snapshot'), '脱敏快照'))
        snapshot_ok = snap.id == data['fingerprints']['redacted_snapshot']
        snapshot_detail = f'快照受理通过，摘要 {snap.id[:12]}'
    except InputError as exc:
        snap, snapshot_ok, snapshot_detail = None, False, f'脱敏快照受理失败：{exc}'
    ok = check('redacted_snapshot_valid', snapshot_ok, snapshot_detail) and ok
    evidence = obj(redacted.get('evidence'), '脱敏证据')
    ok = check('redacted_evidence_fingerprint',
               fingerprint(evidence) == data['fingerprints']['redacted_evidence'], '证据摘要一致') and ok
    inputs = obj(evidence.get('inputs'), '脱敏输入')
    ok = check('ruleset_unchanged', inputs.get('ruleset') == RULESET, inputs.get('ruleset')) and ok

    candidate_checks = []
    if snap is not None:
        stress = scenario.pressure(inputs['pressure'], snap)
        replayed = rehearsal.simulate(snap, inputs['waves'], stress)
        ok = check('replay_matches_evidence', replayed == evidence['result'],
                   '脱敏资料复算结果与包内证据逐字段相等') and ok

        candidate_checks = _candidate_digest(snap, inputs['pressure'])
        recorded_verification = obj(data.get('verification'), '验证记录')
        recorded = recorded_verification.get('candidate_checks')
        # 离线侧没有原档案：只复核包内候选证据可由脱敏快照独立复算，
        # 并核对导出侧写入的归一化关系与本地复算一致。别名表按同源排序编号。
        pod_index = {}
        for index, (source_key, alias_name) in enumerate(aliases['scoped']['pods'].items()):
            if aliases['profile'] == 'full':
                pod_index[source_key] = index
            else:
                namespace = source_key.partition('/')[0]
                pod_index[f'{aliases["namespaces"][namespace]}/{alias_name}'] = index
        node_index = {name: index for index, name in enumerate(sorted(snap.by('nodes')))}
        canonical = _canonical_candidate_checks(candidate_checks, pod_index, node_index)
        # JSON 往返会把归一化字典的整数键序列化为字符串，比较前统一转回整数键。
        recorded_canonical = recorded_verification.get('canonical_candidate_checks') or {}
        recorded_canonical = {int(pod_key): {int(node_key): value
                                             for node_key, value in nodes.items()}
                              for pod_key, nodes in recorded_canonical.items()}
        candidate_ok = (candidate_checks == recorded
                        and canonical == recorded_canonical)
        ok = check('candidate_sets_match', candidate_ok,
                   f'{len(candidate_checks)} 个托管 Pod 的候选资格与原因码一致') and ok
    else:
        ok = check('replay_matches_evidence', False, '快照受理失败，跳过复算与候选核对') and ok
        ok = check('candidate_sets_match', False, '快照受理失败，跳过候选核对') and ok

    necessity = data.get('necessity')
    fields = {row['field'] for row in necessity} if isinstance(necessity, list) else set()
    ok = check('necessity_matrix_complete', fields == {row['field'] for row in NECESSITY},
               f'{len(fields)}/{len(NECESSITY)} 类信息给出保留必要性说明') and ok

    leaks = _leak_scan(redacted, aliases)
    ok = check('no_source_values_leak', not leaks, f'残留原始值 {len(leaks)} 个') and ok

    conclusion = evidence['result']['status']
    return dict(ok=ok, package=data.get('package'), profile=profile,
                redacted_snapshot=snap.id if snap is not None else None, conclusion=conclusion,
                wave_statuses=[wave['status'] for wave in evidence['result']['waves']],
                blocker_codes=[wave['blocker']['code'] if wave['blocker'] else None
                               for wave in evidence['result']['waves']],
                checks=checks, leaks=leaks)
