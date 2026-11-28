"""Schema 1 → Schema 2 迁移与补采恢复。

设计要点：
- 升级是确定性的纯数据变换，不写入时间戳；同一份 Schema 1 永远得到同一 Schema 2，
  因而新快照仍按内容摘要归档，旧档案原样保留、可独立复算。
- Schema 1 无法区分「Pod 没有卷」与「没有取得卷绑定信息」：凡未列出卷的 Pod 一律
  保守标记为 ``unknown``，只有全部 Pod 都已知时迁移才无歧义，否则该快照须补采。
- provenance 记录来源证据摘要、原单位与操作类型，使维护人能从新快照追溯老证据。
"""
from .errors import InputError
from .fields import array, integer, obj, text
from .identity import scoped
from .quantities import from_base

MIGRATION_VERSION = 'perchcape-s1-to-s2-1'
LEGACY_UNITS = {'cpu': 'm', 'memory': 'MiB', 'slots': 'count'}


def collection_required(data):
    """返回仍缺卷绑定信息的 Pod；Schema 1 快照返回空列表（按原契约照常复算）。"""
    if data.get('schema') != 2:
        return []
    return sorted(scoped(pod) for pod in data['pods'] if pod['volume_binding'] == 'unknown')


def upgrade(data1):
    """把已规范化的 Schema 1 快照数据升级为 Schema 2 数据（不落盘）。"""
    if data1['schema'] != 1:
        raise InputError('升级操作只接受 Schema 1 快照')
    source_id = data1.get('id') or _fingerprint(data1)
    nodes = [{**node,
              'capacity': {'cpu': from_base(node['capacity']['cpu'], 'cpu'),
                           'memory': from_base(node['capacity']['memory'], 'memory'),
                           'slots': node['capacity']['slots']}}
             for node in data1['nodes']]
    pods = [{**pod,
             'request': {'cpu': from_base(pod['request']['cpu'], 'cpu'),
                         'memory': from_base(pod['request']['memory'], 'memory')},
             # Schema 1 的空卷列表语义不明，保守视为未取得绑定信息。
             'volume_binding': 'bound' if pod['volumes'] else 'unknown'}
            for pod in data1['pods']]
    provenance = {'origin_snapshot': source_id, 'source_snapshot': source_id,
                  'source_schema': 1, 'migration': MIGRATION_VERSION,
                  'operation': 'upgrade', 'units': dict(LEGACY_UNITS)}
    return {'schema': 2, 'label': data1['label'], 'nodes': nodes,
            'workloads': data1['workloads'], 'pods': pods,
            'volumes': data1['volumes'], 'budgets': data1['budgets'],
            'provenance': provenance}


def supplement(data2, attestations_raw):
    """对须补采的 Schema 2 快照补录卷绑定状态，生成一份新的可复算快照。"""
    if data2.get('schema') != 2:
        raise InputError('补采操作只接受 Schema 2 快照')
    pending = {scoped(pod): pod for pod in data2['pods'] if pod['volume_binding'] == 'unknown'}
    if not pending:
        raise InputError('该快照没有待补采的卷绑定信息，无需补录')
    entries = array(attestations_raw, '卷绑定补录')
    if not entries:
        raise InputError('补录至少需要一条卷绑定证据')
    attested = []
    for raw in entries:
        item = obj(raw, '卷绑定补录项')
        namespace = text(item.get('namespace'), '命名空间')
        name = text(item.get('name'), '对象名称')
        key = f'{namespace}/{name}'
        pod = pending.get(key)
        if pod is None:
            raise InputError(f'{key} 不是待补采的 Pod')
        binding = text(item.get('binding'), '卷绑定状态')
        if binding not in ('absent', 'bound'):
            raise InputError('补录的卷绑定状态必须是 absent 或 bound')
        if binding == 'absent' and pod['volumes']:
            raise InputError(f'{key} 引用了卷，不能补录为未引用卷')
        if binding == 'bound' and not pod['volumes']:
            raise InputError(f'{key} 没有引用卷，不能补录为绑定已采')
        attested.append(dict(namespace=namespace, name=name, binding=binding))
    if len({scoped(item) for item in attested}) != len(attested):
        raise InputError('卷绑定补录包含重复 Pod')
    pods = []
    settled = {scoped(item): item['binding'] for item in attested}
    for pod in data2['pods']:
        key = scoped(pod)
        if key in settled:
            pods.append({**pod, 'volume_binding': settled[key]})
        else:
            pods.append(dict(pod))
    previous = data2.get('provenance') or {}
    origin = previous.get('origin_snapshot', _fingerprint(data2))
    provenance = {'origin_snapshot': origin, 'source_snapshot': _fingerprint(data2),
                  'source_schema': 2, 'migration': MIGRATION_VERSION,
                  'operation': 'supplement', 'units': dict(LEGACY_UNITS),
                  'attested': sorted(attested, key=scoped)}
    return {**data2, 'pods': pods, 'provenance': provenance}


def validate_provenance(raw):
    """Schema 2 受理时校验 provenance（若存在）。"""
    if 'provenance' not in raw:
        return None
    data = obj(raw['provenance'], '快照来源')
    for field in ('origin_snapshot', 'source_snapshot', 'migration'):
        value = text(data.get(field), f'快照来源.{field}')
        if field.endswith('snapshot') and len(value) != 64:
            raise InputError(f'快照来源.{field} 必须是 64 位摘要')
    integer(data.get('source_schema'), '快照来源.source_schema', 1, 2)
    operation = text(data.get('operation'), '快照来源.operation')
    if operation not in ('upgrade', 'supplement'):
        raise InputError('快照来源.operation 必须是 upgrade 或 supplement')
    units = obj(data.get('units'), '快照来源.units')
    for kind, unit in LEGACY_UNITS.items():
        if text(units.get(kind), f'快照来源.units.{kind}') != unit:
            raise InputError(f'快照来源.units.{kind} 必须记录原单位 {unit}')
    if operation == 'supplement':
        records = array(data.get('attested'), '快照来源.attested')
        keys = set()
        for record in records:
            entry = obj(record, '卷绑定补录项')
            key = f"{text(entry.get('namespace'), '命名空间')}/{text(entry.get('name'), '对象名称')}"
            if key in keys:
                raise InputError('快照来源.attested 含重复 Pod')
            keys.add(key)
            if text(entry.get('binding'), '卷绑定状态') not in ('absent', 'bound'):
                raise InputError('快照来源.attested 的绑定状态必须是 absent 或 bound')
    return data


def _fingerprint(data):
    from .canonical import fingerprint
    return fingerprint(data)
