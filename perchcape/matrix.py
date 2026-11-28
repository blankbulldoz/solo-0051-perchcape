from .errors import InputError
from .fields import array, identity, integer, mapping, obj, text, texts


ROLES = ('source', 'target')
FLOOR_KINDS = ('cpu', 'memory', 'slots')


def generations(value, field):
    result = {}
    for key, gen in obj(value, field).items():
        result[text(key, field)] = integer(gen, f'{field} {key}', 0, 999)
    return result


def accepted(value, field):
    gens = [integer(gen, field, 0, 999) for gen in array(value, field)]
    if not gens:
        raise InputError(f'{field} 至少需要一个可接受代次')
    if len(set(gens)) != len(gens):
        raise InputError(f'{field} 不能包含重复代次')
    return sorted(gens)


def read_container(name, raw):
    data = obj(raw, f'容器 {name}')
    arches = texts(data.get('arches'), f'容器 {name} 架构')
    if not arches:
        raise InputError(f'容器 {name} 至少声明一个镜像架构')
    components = {text(comp, f'容器 {name} 组件'): accepted(gens, f'容器 {name} 组件 {comp}')
                  for comp, gens in obj(data.get('components', {}), f'容器 {name} 组件').items()}
    return dict(arches=arches, components=components)


def read_pool(raw):
    data = obj(raw, '池')
    role = text(data.get('role'), '池角色')
    if role not in ROLES:
        raise InputError('池角色必须是 source 或 target')
    nodes = texts(data.get('nodes'), '池节点')
    if not nodes:
        raise InputError('池至少需要一个节点')
    return dict(name=identity(data.get('name'), '池名'), role=role,
                arch=text(data.get('arch'), '池架构'),
                components=generations(data.get('components', {}), '池组件'), nodes=nodes)


def read_workloads(raw, snapshot):
    known = snapshot.by('workloads')
    result = {}
    for key, entry in obj(raw, '矩阵工作负载').items():
        namespace, _, name = key.partition('/')
        if not namespace or not name or '/' in name:
            raise InputError(f'矩阵工作负载标识必须是 命名空间/名称：{key}')
        if key not in known:
            raise InputError(f'矩阵引用未知工作负载 {key}')
        containers = {identity(cname, '容器名'): read_container(cname, container)
                      for cname, container in obj(entry, f'工作负载 {key}').items()}
        if not containers:
            raise InputError(f'工作负载 {key} 至少需要一个容器')
        result[key] = dict(containers=containers)
    managed = {f'{pod["namespace"]}/{pod["owner"]}' for pod in snapshot.data['pods'] if pod['mode'] == 'managed'}
    missing = managed - result.keys()
    if missing:
        raise InputError(f'矩阵缺少工作负载 {", ".join(sorted(missing))}')
    return result


def read_matrix(raw, snapshot):
    data = obj(raw, '兼容矩阵')
    pools = [read_pool(entry) for entry in array(data.get('pools'), '池')]
    if len({pool['name'] for pool in pools}) != len(pools):
        raise InputError('池名称不能重复')
    roles = {pool['role'] for pool in pools}
    if 'source' not in roles or 'target' not in roles:
        raise InputError('矩阵至少需要一个来源池和一个目标池')
    known = snapshot.by('nodes')
    membership = {}
    for pool in pools:
        for node in pool['nodes']:
            if node not in known:
                raise InputError(f'矩阵引用未知节点 {node}')
            if node in membership:
                raise InputError(f'节点重复出现在多个池 {node}')
            membership[node] = pool['name']
    unclassified = sorted(known.keys() - membership.keys())
    if unclassified:
        raise InputError(f'节点未归入任何池 {", ".join(unclassified)}')
    return dict(pools=sorted(pools, key=lambda pool: pool['name']),
                workloads=read_workloads(data.get('workloads'), snapshot))


def pools_by_name(matrix):
    return {pool['name']: pool for pool in matrix['pools']}


def node_pool_map(matrix):
    return {node: pool['name'] for pool in matrix['pools'] for node in pool['nodes']}


def read_moves(raw, matrix):
    moves = []
    pools = pools_by_name(matrix)
    for entry in array(raw, '迁移'):
        move = obj(entry, '迁移')
        workload = text(move.get('workload'), '迁移工作负载')
        target = text(move.get('to'), '迁移目标池')
        if workload not in matrix['workloads']:
            raise InputError(f'迁移引用矩阵外的工作负载 {workload}')
        if target not in pools:
            raise InputError(f'迁移引用未知池 {target}')
        moves.append(dict(workload=workload, to=target))
    return moves


def read_floor(raw):
    if raw is None:
        return None
    floor = obj(raw, '退回余量下限')
    unknown = sorted(set(floor) - set(FLOOR_KINDS))
    if unknown:
        raise InputError(f'退回余量下限含未知维度 {", ".join(unknown)}')
    return {kind: integer(floor.get(kind, 0), f'退回余量下限 {kind}') for kind in FLOOR_KINDS}


def read_plan(raw, snapshot):
    data = obj(raw, '换代方案')
    matrix = read_matrix(data.get('matrix'), snapshot)
    pools = pools_by_name(matrix)
    membership = node_pool_map(matrix)
    known = snapshot.by('nodes')
    batches = []
    moved = set()
    retired = set()
    for value in array(data.get('batches'), '批次'):
        batch = obj(value, '批次')
        wait = integer(batch.get('wait', 0), '批次前等待分钟', 0, 10_080)
        patch = {text(node, '补丁节点'): generations(change, f'补丁 {node}')
                 for node, change in obj(batch.get('patch', {}), '批次补丁').items()}
        moves = read_moves(batch.get('move', []), matrix)
        retire = texts(batch.get('retire', []), '退役节点')
        if not patch and not moves and not retire:
            raise InputError('批次至少包含一项迁移、补丁或退役')
        for node in patch:
            if node not in known:
                raise InputError(f'补丁引用未知节点 {node}')
            if node in retired:
                raise InputError(f'补丁引用已退役节点 {node}')
        for node in retire:
            if node not in known:
                raise InputError(f'退役引用未知节点 {node}')
            if pools[membership[node]]['role'] != 'source':
                raise InputError(f'只能退役来源池节点 {node}')
        overlap = sorted(set(patch) & set(retire))
        if overlap:
            raise InputError(f'同一批次不能同时补丁与退役 {", ".join(overlap)}')
        repeated = sorted(moved & {move['workload'] for move in moves})
        if repeated:
            raise InputError(f'工作负载重复迁移 {", ".join(repeated)}')
        again = sorted(retired & set(retire))
        if again:
            raise InputError(f'节点重复退役 {", ".join(again)}')
        moved.update(move['workload'] for move in moves)
        retired.update(retire)
        batches.append(dict(wait=wait, patch=patch, move=moves, retire=retire))
    if not batches or len(batches) > 64:
        raise InputError('请输入 1–64 个换代批次')
    return dict(matrix=matrix, batches=batches, rollback_floor=read_floor(data.get('rollback_floor')))
