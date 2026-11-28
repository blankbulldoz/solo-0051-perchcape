"""Offline conversion of native Kubernetes JSON documents into a Schema 1 snapshot.

The collector team dumps native resources (Node, Pod, controllers, PodDisruptionBudget
and PersistentVolume/PersistentVolumeClaim lists) into one directory.  This module
performs a deterministic, offline conversion and records every object that cannot be
mapped without loss so a maintainer can locate the original manifest and decide whether
the partial evidence is acceptable.
"""
import json
from hashlib import sha256
from pathlib import Path

from . import snapshot
from .errors import InputError

# Group-version kinds the rehearsal model understands.
NODE = 'v1/Node'
POD = 'v1/Pod'
PV = 'v1/PersistentVolume'
PVC = 'v1/PersistentVolumeClaim'
PDB_KINDS = {'policy/v1/PodDisruptionBudget', 'policy/v1beta1/PodDisruptionBudget'}
DEPLOYMENT_KINDS = {'apps/v1/Deployment'}
REPLICASET_KINDS = {'apps/v1/ReplicaSet', 'extensions/v1beta1/ReplicaSet'}
STATEFULSET_KINDS = {'apps/v1/StatefulSet'}
DAEMONSET_KINDS = {'apps/v1/DaemonSet', 'extensions/v1beta1/DaemonSet'}
JOB_KINDS = {'batch/v1/Job', 'batch/v1beta1/CronJob', 'batch/v1/CronJob'}
CONTROLLER_KINDS = (DEPLOYMENT_KINDS | REPLICASET_KINDS | STATEFULSET_KINDS
                    | DAEMONSET_KINDS | JOB_KINDS)

ZONE_LABELS = ('topology.kubernetes.io/zone', 'failure-domain.beta.kubernetes.io/zone')
SEVERITIES = ('error', 'warning', 'info')


class Findings:
    """Collects conversion findings and keeps each one traceable to its source document."""

    def __init__(self):
        self.items = []

    def add(self, severity, code, message, locator, **extra):
        if severity not in SEVERITIES:
            raise ValueError(f'未知发现级别 {severity}')
        identity = sha256(
            json.dumps([severity, code, locator, extra], sort_keys=True,
                       ensure_ascii=False).encode('utf-8')).hexdigest()[:12]
        record = {'id': identity, 'severity': severity, 'code': code, 'message': message,
                  'locator': locator, **extra}
        if record not in self.items:
            self.items.append(record)

    def error(self, *args, **kwargs):
        self.add('error', *args, **kwargs)

    def warning(self, *args, **kwargs):
        self.add('warning', *args, **kwargs)

    def info(self, *args, **kwargs):
        self.add('info', *args, **kwargs)

    def counts(self):
        return {level: sum(1 for item in self.items if item['severity'] == level)
                for level in SEVERITIES}


def locator_of(doc, index):
    metadata = doc.get('metadata') if isinstance(doc, dict) else None
    metadata = metadata if isinstance(metadata, dict) else {}
    kind = str(doc.get('kind') or 'Unknown') if isinstance(doc, dict) else 'Unknown'
    return {'file': doc['__file'], 'index': index, 'kind': kind,
            'namespace': metadata.get('namespace'), 'name': metadata.get('name')}


def iter_entries(payload, where):
    if isinstance(payload, dict) and payload.get('kind') == 'List' and isinstance(payload.get('items'), list):
        for offset, entry in enumerate(payload['items']):
            yield entry, f'{where} items[{offset}]'
    elif isinstance(payload, list):
        for offset, entry in enumerate(payload):
            yield entry, f'{where}[{offset}]'
    else:
        yield payload, where


def load_documents(paths):
    """Load JSON documents from files or directories; each file may hold one object or a list."""
    files = []
    for raw_path in paths:
        path = Path(raw_path)
        if path.is_dir():
            files.extend(sorted(candidate for candidate in path.rglob('*')
                                if candidate.is_file() and candidate.suffix.lower() == '.json'))
        elif path.is_file():
            files.append(path)
        else:
            raise InputError(f'清单路径不存在: {path}')
    if not files:
        raise InputError('未找到任何 JSON 清单')
    documents = []
    for file_path in sorted(files):
        try:
            payload = json.loads(file_path.read_bytes())
        except (ValueError, UnicodeError) as exc:
            raise InputError(f'{file_path} 不是合法 JSON: {exc}') from exc
        for entry, where in iter_entries(payload, str(file_path)):
            entry = check_document(entry, where)
            entry = dict(entry)
            entry['__file'] = file_path.name
            documents.append(entry)
    return documents


def check_document(entry, where):
    if not isinstance(entry, dict) or not entry.get('kind') or not entry.get('apiVersion'):
        raise InputError(f'{where} 缺少 apiVersion/kind，无法定位资源身份')
    metadata = entry.get('metadata')
    if not isinstance(metadata, dict) or not metadata.get('name'):
        raise InputError(f'{where} 缺少 metadata.name')
    return entry


def gvk(doc):
    return f'{doc["apiVersion"]}/{doc["kind"]}'


def index_documents(documents):
    index = {}
    identities = {}
    for position, doc in enumerate(documents):
        metadata = doc['metadata']
        scope = metadata.get('namespace') or ''
        key = (gvk(doc), scope, metadata['name'])
        if key in identities:
            raise InputError(
                f'清单含重复对象 {doc["kind"]} {scope + "/" if scope else ""}{metadata["name"]}'
                f'（{identities[key]["__file"]} 与 {doc["__file"]}）')
        identities[key] = doc
        index.setdefault(gvk(doc), {})[(scope, metadata['name'])] = (doc, position)
    return index


def find_controller(index, namespace, name):
    for kind in CONTROLLER_KINDS:
        hit = index.get(kind, {}).get((namespace, name))
        if hit:
            return hit
    return None


def parse_quantity(value, kind):
    """Parse Kubernetes resource quantities into integer millicores, MiB or pod slots."""
    if value is None:
        return 0
    text = str(value).strip()
    if not text:
        return 0
    if kind == 'slots':
        return int(text)
    if kind == 'cpu':
        if text.endswith('m'):
            return int(float(text[:-1]))
        return int(round(float(text) * 1000))
    units = {'Ki': 1 / 1024, 'Mi': 1.0, 'Gi': 1024, 'Ti': 1024 * 1024,
             'K': 1000 / (1024 * 1024), 'M': 1_000_000 / (1024 * 1024),
             'G': 1_000_000_000 / (1024 * 1024)}
    for suffix, factor in units.items():
        if text.endswith(suffix):
            return int(round(float(text[: -len(suffix)]) * factor))
    return int(round(int(text) / (1024 * 1024)))


def encode_taint(taint):
    key = taint.get('key', '')
    value = taint.get('value')
    effect = taint.get('effect', '')
    if value:
        return f'{key}={value}:{effect}'
    return f'{key}:{effect}'


def first_present(mapping, keys):
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ''):
            return value
    return None


def convert_nodes(documents, findings):
    nodes = []
    for position, doc in enumerate(documents):
        if gvk(doc) != NODE:
            continue
        locator = locator_of(doc, position)
        metadata = doc['metadata']
        labels = metadata.get('labels') if isinstance(metadata.get('labels'), dict) else {}
        zone = first_present(labels, ZONE_LABELS)
        if zone is None:
            zone = 'unknown'
            findings.error('node_zone_missing', '节点缺少拓扑区标签，无法无损确定落区', locator)
        spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
        status = doc.get('status') if isinstance(doc.get('status'), dict) else {}
        allocatable = status.get('allocatable') if isinstance(status.get('allocatable'), dict) else {}
        capacity = status.get('capacity') if isinstance(status.get('capacity'), dict) else {}
        source = allocatable if allocatable else capacity
        if not allocatable and capacity:
            findings.warning('node_capacity_fallback', '节点缺少 allocatable，回退使用 capacity', locator)
        if not source:
            findings.error('node_capacity_missing', '节点缺少 allocatable/capacity，承载量按零处理', locator)
        taints = []
        for taint in spec.get('taints', []) or []:
            if not isinstance(taint, dict):
                continue
            encoded = encode_taint(taint)
            taints.append(encoded)
            if taint.get('effect') == 'PreferNoSchedule':
                findings.warning('prefer_no_schedule', 'PreferNoSchedule 污点在预演模型中按硬污点处理',
                                 locator, taint=encoded)
        unschedulable = bool(spec.get('unschedulable', False))
        nodes.append({
            'name': metadata['name'], 'uid': str(metadata.get('uid') or metadata['name']),
            'zone': str(zone),
            'capacity': {
                'cpu': parse_quantity(source.get('cpu'), 'cpu'),
                'memory': parse_quantity(source.get('memory'), 'memory'),
                'slots': parse_quantity(source.get('pods'), 'slots')},
            'labels': {str(k): str(v) for k, v in labels.items()},
            'taints': taints,
            'schedulable': not unschedulable,
        })
    return nodes


def extract_pv_zones(doc, findings, locator):
    """Return the union of zone labels allowed by a PV; None when no hard zone term exists."""
    spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
    labels = doc.get('metadata', {}).get('labels')
    labels = labels if isinstance(labels, dict) else {}
    direct = [str(labels[key]) for key in ZONE_LABELS if labels.get(key)]
    affinity = spec.get('nodeAffinity')
    terms = []
    if isinstance(affinity, dict):
        required = affinity.get('required')
        if isinstance(required, dict):
            for term in required.get('nodeSelectorTerms', []) or []:
                term_zones = set()
                unsupported = False
                for requirement in term.get('matchExpressions', []) or []:
                    if not isinstance(requirement, dict):
                        continue
                    key = requirement.get('key')
                    operator = requirement.get('operator')
                    values = requirement.get('values') or []
                    if key in ZONE_LABELS and operator in ('In', 'Equals'):
                        term_zones.update(str(v) for v in values)
                    elif key in ZONE_LABELS:
                        unsupported = True
                if unsupported:
                    findings.error('pv_zone_expression', 'PV 节点亲和含非 In/Equals 区条件，无法无损展开',
                                   locator)
                if term_zones:
                    terms.append(term_zones)
    zones = set(direct)
    if terms:
        if len(terms) > 1:
            findings.warning('pv_multi_zone_terms', 'PV 含多组节点选择条件，按可满足任一组取并集',
                             locator, term_count=len(terms))
        zones.update(*terms) if len(terms) == 1 else zones.update(set().union(*terms))
    return sorted(zones) or None


def convert_volumes(documents, index, notes, findings):
    """Build namespace-scoped volumes from PVC/PV pairs and report every degraded binding."""
    pv_by_claim = {}
    for position, doc in enumerate(documents):
        if gvk(doc) != PV:
            continue
        spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
        claim = spec.get('claimRef')
        if isinstance(claim, dict) and claim.get('namespace') and claim.get('name'):
            pv_by_claim[(claim['namespace'], claim['name'])] = (doc, position)

    volumes = []
    skipped = set()
    for position, doc in enumerate(documents):
        if gvk(doc) != PVC:
            continue
        metadata = doc['metadata']
        namespace, name = metadata.get('namespace') or 'default', metadata['name']
        scope = f'{namespace}/{name}'
        locator = locator_of(doc, position)
        spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
        phase = (doc.get('status') or {}).get('phase')
        bound = pv_by_claim.get((namespace, name))
        note_zones = (notes.get('volume_zones') or {}).get(scope)
        zones = None
        if bound:
            pv_doc, pv_position = bound
            zones = extract_pv_zones(pv_doc, findings, locator_of(pv_doc, pv_position))
            if zones is None:
                findings.error('pv_without_zone', '已绑定 PV 无法推出可挂载区，卷证据不完整',
                               locator, persistent_volume=pv_doc['metadata']['name'])
        else:
            if phase != 'Bound':
                findings.warning('pvc_unbound', 'PVC 尚未绑定 PV，落区只能依赖采集说明',
                                 locator, phase=phase or 'Unknown')
            else:
                findings.error('pvc_bound_pv_missing', 'PVC 标记已绑定但清单缺少对应 PV', locator)
        if zones is None and note_zones:
            zones = sorted(str(v) for v in note_zones)
            findings.warning('zone_from_notes', '卷允许区来自采集说明而非清单，需人工确认',
                             locator, zones=zones)
        if zones is None:
            findings.error('volume_unresolved', '卷无法确定允许区，已从快照省略并剥离 Pod 引用',
                           locator)
            skipped.add(scope)
            continue
        volumes.append({'namespace': namespace, 'name': name, 'zones': zones})
    return volumes, skipped


def controller_root(doc, index, chain=None):
    """Walk ownerReferences through intermediate controllers to the top workload."""
    chain = chain if chain is not None else []
    metadata = doc['metadata']
    owner_refs = [ref for ref in doc.get('metadata', {}).get('ownerReferences', []) or []
                  if isinstance(ref, dict) and ref.get('controller')]
    if not owner_refs:
        return doc, chain
    ref = owner_refs[0]
    namespace = ref.get('namespace') or metadata.get('namespace') or 'default'
    parent_hit = find_controller(index, namespace, ref['name'])
    if parent_hit is None or gvk(parent_hit[0]) == gvk(doc):
        return doc, chain
    parent, _ = parent_hit
    return controller_root(parent, index, chain + [parent])


def convert_workloads(documents, index, notes, findings):
    workloads = []
    seen = set()
    for position, doc in enumerate(documents):
        kind = gvk(doc)
        if kind not in (DEPLOYMENT_KINDS | REPLICASET_KINDS | STATEFULSET_KINDS | JOB_KINDS):
            continue
        root, chain = controller_root(doc, index)
        root_kind = gvk(root)
        if root_kind in DAEMONSET_KINDS:
            continue
        metadata = root['metadata']
        scope = f"{metadata.get('namespace') or 'default'}/{metadata['name']}"
        if scope in seen:
            continue
        seen.add(scope)
        root_position = next(pos for pos, candidate in enumerate(documents) if candidate is root)
        locator = locator_of(root, root_position)
        if root_kind in JOB_KINDS:
            findings.warning('job_as_workload', 'Job/CronJob 按通用工作负载近似，预算分母可能偏离实际语义',
                             locator)
        spec = root.get('spec') if isinstance(root.get('spec'), dict) else {}
        desired = spec.get('replicas')
        if desired is None:
            if root_kind in STATEFULSET_KINDS:
                desired = 1
            else:
                desired = 1
                findings.warning('desired_missing', '控制器缺少 replicas，按 1 个期望副本处理', locator)
        warmup_note = (notes.get('workload_warmup') or {}).get(scope)
        warmup = int(warmup_note) if warmup_note is not None else 0
        if warmup_note is not None:
            findings.warning('warmup_from_notes', '工作负载回暖时长来自采集说明', locator, warmup=warmup)
        else:
            findings.info('warmup_default', '清单不含回暖时长，按 0 分钟处理', locator)
        workloads.append({'namespace': metadata.get('namespace') or 'default',
                          'name': metadata['name'], 'desired': int(desired), 'warmup': warmup})
    return workloads, seen


def pod_mode(pod_doc, root, index, notes, findings, locator):
    scope = f"{pod_doc['metadata'].get('namespace') or 'default'}/{pod_doc['metadata']['name']}"
    override = (notes.get('pod_modes') or {}).get(scope)
    if override:
        if override not in ('managed', 'daemon', 'pinned'):
            raise InputError(f'采集说明中的 Pod 模式非法: {scope}={override}')
        findings.warning('mode_from_notes', 'Pod 模式来自采集说明', locator, mode=override)
        return override
    if root is not None and gvk(root) in DAEMONSET_KINDS:
        return 'daemon'
    owner_refs = pod_doc['metadata'].get('ownerReferences') or []
    controlling = [ref for ref in owner_refs if isinstance(ref, dict) and ref.get('controller')]
    if root is None or gvk(root) == POD:
        if not controlling:
            findings.warning('bare_pod_pinned', '裸 Pod 无控制器，按不可撤离的 pinned 处理', locator)
        else:
            findings.error('owner_unresolved', 'Pod 的控制器链无法在清单中闭合，按 pinned 处理', locator,
                           owner=controlling[0].get('name'))
        return 'pinned'
    if gvk(root) in JOB_KINDS:
        return 'managed'
    return 'managed'


def expand_tolerations(tolerations, node_taints):
    """Expand Exists tolerations against the taints actually present on the pod's node."""
    result = set()
    for toleration in tolerations or []:
        if not isinstance(toleration, dict):
            continue
        operator = toleration.get('operator', 'Equal')
        effect = toleration.get('effect', '')
        key = toleration.get('key', '')
        if operator == 'Exists':
            matched = [taint for taint in node_taints
                       if (not key or taint.startswith(key + '=') or taint.startswith(key + ':'))
                       and (not effect or taint.endswith(':' + effect))]
            result.update(matched)
        elif toleration.get('value'):
            result.add(f"{key}={toleration['value']}:{effect}")
        else:
            result.add(f'{key}:{effect}')
    return sorted(result)


def pod_requests(doc, findings, locator):
    spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
    cpu = memory = 0
    saw_init = False
    for container in spec.get('containers', []) or []:
        if not isinstance(container, dict):
            continue
        requests = container.get('resources', {}).get('requests', {})
        requests = requests if isinstance(requests, dict) else {}
        cpu += parse_quantity(requests.get('cpu'), 'cpu')
        memory += parse_quantity(requests.get('memory'), 'memory')
    init_cpu = init_memory = 0
    for container in spec.get('initContainers', []) or []:
        if not isinstance(container, dict):
            continue
        requests = container.get('resources', {}).get('requests', {})
        requests = requests if isinstance(requests, dict) else {}
        init_cpu = max(init_cpu, parse_quantity(requests.get('cpu'), 'cpu'))
        init_memory = max(init_memory, parse_quantity(requests.get('memory'), 'memory'))
        saw_init = True
    if saw_init and (init_cpu > cpu or init_memory > memory):
        findings.info('init_container_requests', 'init 容器请求高于常规容器之和，已取较大值', locator)
    requests = {'cpu': max(cpu, init_cpu), 'memory': max(memory, init_memory)}
    if requests == {'cpu': 0, 'memory': 0}:
        findings.warning('pod_requests_missing', 'Pod 未声明资源请求，按零请求处理', locator)
    return requests


def pod_ready(doc):
    for condition in doc.get('status', {}).get('conditions', []) or []:
        if isinstance(condition, dict) and condition.get('type') == 'Ready':
            return condition.get('status') == 'True'
    return False


def convert_pods(documents, index, volumes, skipped_volumes, taints_by_node, node_names, notes, findings):
    pods = []
    for position, doc in enumerate(documents):
        if gvk(doc) != POD:
            continue
        locator = locator_of(doc, position)
        metadata = doc['metadata']
        namespace = metadata.get('namespace') or 'default'
        spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
        node_name = spec.get('nodeName')
        if not node_name:
            findings.warning('pod_unscheduled', 'Pod 尚未绑定节点，未纳入预演快照', locator)
            continue
        if node_name not in node_names:
            findings.error('pod_node_missing', 'Pod 所在节点不在清单中，无法核对容量与落区，Pod 已省略',
                           locator, node=node_name)
            continue
        root, chain = controller_root(doc, index)
        mode = pod_mode(doc, root, index, notes, findings, locator)
        if chain and mode == 'managed':
            findings.info('owner_chain', 'Pod 经中间控制器归属上层工作负载', locator,
                          chain=[c['metadata']['name'] for c in chain])
        owner = (root['metadata']['name']
                 if mode == 'managed' and root is not None and gvk(root) != POD else None)
        labels = metadata.get('labels') if isinstance(metadata.get('labels'), dict) else {}
        selector = spec.get('nodeSelector') if isinstance(spec.get('nodeSelector'), dict) else {}
        tolerations = expand_tolerations(spec.get('tolerations'), taints_by_node.get(node_name, []))
        known_volumes = {f'{namespace}/{v["name"]}' for v in volumes}
        volume_names = []
        for volume in spec.get('volumes', []) or []:
            if not isinstance(volume, dict):
                continue
            claim = volume.get('persistentVolumeClaim')
            if not isinstance(claim, dict) or not claim.get('claimName'):
                continue
            scope = f'{namespace}/{claim["claimName"]}'
            if scope in skipped_volumes:
                findings.error('pod_volume_dropped', 'Pod 引用的卷因无法落区被省略，该 Pod 的卷约束证据不完整',
                               locator, volume=claim['claimName'])
                continue
            if scope not in known_volumes:
                findings.error('pod_claim_missing', 'Pod 引用的 PVC 不在清单中，引用已省略',
                               locator, volume=claim['claimName'])
                continue
            volume_names.append(claim['claimName'])
        pods.append({
            'namespace': namespace, 'name': metadata['name'],
            'uid': str(metadata.get('uid') or f'{namespace}/{metadata["name"]}'),
            'node': node_name, 'owner': owner, 'mode': mode, 'ready': pod_ready(doc),
            'request': pod_requests(doc, findings, locator),
            'labels': {str(k): str(v) for k, v in labels.items()},
            'node_selector': {str(k): str(v) for k, v in selector.items()},
            'tolerations': tolerations, 'volumes': sorted(set(volume_names)),
        })
    return pods


def convert_budgets(documents, findings):
    budgets = []
    for position, doc in enumerate(documents):
        if gvk(doc) not in PDB_KINDS:
            continue
        locator = locator_of(doc, position)
        if gvk(doc) == 'policy/v1beta1/PodDisruptionBudget':
            findings.warning('legacy_pdb_api', 'policy/v1beta1 PDB 已弃用，按 v1 语义转换', locator)
        metadata = doc['metadata']
        spec = doc.get('spec') if isinstance(doc.get('spec'), dict) else {}
        selector = spec.get('selector') if isinstance(spec.get('selector'), dict) else {}
        match_labels = selector.get('matchLabels')
        expressions = selector.get('matchExpressions')
        if expressions:
            findings.error('pdb_selector_unsupported', 'PDB 使用 matchExpressions，等值选择器模型无法无损表达，预算已省略',
                           locator)
            continue
        if not match_labels:
            findings.info('pdb_empty_selector', 'PDB 选择器为空，按匹配命名空间全部托管 Pod 处理', locator)
            match_labels = {}
        payload = {'namespace': metadata.get('namespace') or 'default',
                   'name': metadata['name'], 'selector': {str(k): str(v) for k, v in match_labels.items()}}
        if 'minAvailable' in spec and 'maxUnavailable' in spec:
            raise InputError(f'PDB {metadata["name"]} 同时声明 minAvailable 与 maxUnavailable')
        if 'minAvailable' in spec:
            payload['min_available'] = normalize_pdb_value(spec['minAvailable'])
        elif 'maxUnavailable' in spec:
            payload['max_unavailable'] = normalize_pdb_value(spec['maxUnavailable'])
        else:
            findings.error('pdb_bound_missing', 'PDB 未声明任何可用数边界，预算已省略', locator)
            continue
        budgets.append(payload)
    return budgets


def normalize_pdb_value(value):
    if isinstance(value, str) and value.endswith('%') and value[:-1].isdigit():
        return f'{int(value[:-1])}%'
    if isinstance(value, int):
        return value
    raise InputError(f'PDB 边界值无法识别: {value!r}')


def load_notes(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise InputError('采集说明必须是 JSON 对象')
    allowed = {'label', 'volume_zones', 'workload_warmup', 'pod_modes', 'comments'}
    unknown = set(raw) - allowed
    if unknown:
        raise InputError(f'采集说明含未知字段: {", ".join(sorted(unknown))}')
    for key in ('volume_zones', 'workload_warmup', 'pod_modes'):
        value = raw.get(key, {})
        if not isinstance(value, dict):
            raise InputError(f'采集说明 {key} 必须是对象')
    if not isinstance(raw.get('comments', []), list):
        raise InputError('采集说明 comments 必须是数组')
    label = raw.get('label')
    if label is not None and (not isinstance(label, str) or not label.strip() or len(label) > 200):
        raise InputError('采集说明 label 必须是 1–200 字符的字符串')
    for scope, zones in raw.get('volume_zones', {}).items():
        if not isinstance(zones, list) or not zones or any(not isinstance(z, str) for z in zones):
            raise InputError(f'采集说明 {scope} 的允许区必须是非空字符串数组')
    for scope, warmup in raw.get('workload_warmup', {}).items():
        if type(warmup) is not int or not 0 <= warmup <= 10_080:
            raise InputError(f'采集说明 {scope} 的回暖时长必须是 0–10080 的整数')
    for scope, mode in raw.get('pod_modes', {}).items():
        if mode not in ('managed', 'daemon', 'pinned'):
            raise InputError(f'采集说明 {scope} 的 Pod 模式非法: {mode}')
    return raw


def validate_note_targets(notes, known_pvcs, workloads, pods, findings):
    workload_scopes = {f'{w["namespace"]}/{w["name"]}' for w in workloads}
    pod_scopes = {f'{p["namespace"]}/{p["name"]}' for p in pods}
    for scope in notes.get('volume_zones', {}):
        if scope not in known_pvcs:
            raise InputError(f'采集说明指向未知卷 {scope}')
    for scope in notes.get('workload_warmup', {}):
        if scope not in workload_scopes:
            raise InputError(f'采集说明指向未知工作负载 {scope}')
    for scope in notes.get('pod_modes', {}):
        if scope not in pod_scopes:
            raise InputError(f'采集说明指向未知 Pod {scope}')
    for comment in notes.get('comments', []):
        if not isinstance(comment, str) or not comment.strip():
            raise InputError('采集说明 comments 必须是非空字符串')
        findings.info('collector_note', '采集团队附言', {'file': '<notes>', 'kind': 'Note'}, text=comment)


def import_manifests(paths, notes_raw=None):
    """Convert native Kubernetes JSON files into a validated Schema 1 snapshot plus findings."""
    findings = Findings()
    notes = load_notes(notes_raw)
    documents = load_documents(paths)
    return convert_documents(documents, notes, findings)


def import_documents(embedded, notes_raw=None):
    """Convert already-loaded native Kubernetes documents (each may carry a __file source)."""
    findings = Findings()
    notes = load_notes(notes_raw)
    documents = []
    position = 0
    for container in embedded:
        for entry, _ in iter_entries(container, f'document-{position}'):
            entry = check_document(entry, f'第 {position} 个清单文档')
            entry = dict(entry)
            entry.setdefault('__file', f'document-{position}.json')
            documents.append(entry)
            position += 1
    return convert_documents(documents, notes, findings)


def convert_documents(documents, notes, findings):
    index = index_documents(documents)

    nodes = convert_nodes(documents, findings)
    volumes, skipped_volumes = convert_volumes(documents, index, notes, findings)
    workloads, _ = convert_workloads(documents, index, notes, findings)
    taints_by_node = {node['name']: node['taints'] for node in nodes}
    pods = convert_pods(documents, index, volumes, skipped_volumes, taints_by_node,
                        {node['name'] for node in nodes}, notes, findings)
    budgets = convert_budgets(documents, findings)

    label = notes.get('label') or '原生清单离线导入'
    assembled = {'schema': 1, 'label': label, 'nodes': nodes, 'workloads': workloads,
                 'pods': pods, 'volumes': volumes, 'budgets': budgets}
    known_pvcs = {f"{d['metadata'].get('namespace') or 'default'}/{d['metadata']['name']}"
                  for d in documents if gvk(d) == PVC}
    validate_note_targets(notes, known_pvcs, workloads, pods, findings)
    # The native snapshot is forced through the same Schema 1 contract as a hand-written one.
    normalized = snapshot.read(assembled).data
    counts = findings.counts()
    status = 'review' if counts['error'] else 'ok'
    return {'status': status, 'snapshot': normalized, 'findings': findings.items,
            'finding_counts': counts,
            'sources': sorted({doc['__file'] for doc in documents})}


def accept_findings(report, finding_ids):
    """Mark a maintainer decision on individual findings without altering the snapshot."""
    known = {item['id']: item for item in report['findings']}
    unknown = sorted(set(finding_ids) - set(known))
    if unknown:
        raise InputError(f'未知发现标识: {", ".join(unknown)}')
    accepted = list(report.get('accepted_findings', []))
    for finding_id in finding_ids:
        if finding_id not in accepted:
            accepted.append(finding_id)
    open_errors = [item['id'] for item in report['findings']
                   if item['severity'] == 'error' and item['id'] not in accepted]
    reviewed = dict(report)
    reviewed['accepted_findings'] = sorted(accepted)
    reviewed['status'] = 'accepted' if not open_errors else 'review'
    return reviewed
