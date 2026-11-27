"""扩容救援：为容量阻断的波次在维护人扩容目录中寻找可申请的临时节点方案。

目录按整机报价：每个规格给出可开区、整机价格与数量上限，所有临时节点在同一
交付时刻一次到位。方案必须让被阻断波次的全部托管 Pod（含受卷区硬约束的 Pod）
落到既有节点或临时节点上，而不是把各项缺口简单相加。
"""
from . import scenario
from .errors import InputError
from .fields import array, identity, integer, mapping, obj, texts
from .placement import assign
from .pods import request
from .rehearsal import simulate
from .resources import Resources, total
from .snapshot import Snapshot
from .state import State
from .wave import moving_targets, rehearse

MAX_SKUS = 8
MAX_MACHINES = 12
MAX_TRIES = 200_000
ALTERNATIVES = 3
PLACEMENT_BLOCKERS = {'no_placement'}


def read_catalog(raw):
    """受理扩容目录，归一化后随请求一起参与稳定摘要。"""
    data = obj(raw, '扩容目录')
    entries = []
    seen = set()
    for value in array(data.get('catalog'), '扩容规格'):
        item = obj(value, '扩容规格')
        name = identity(item.get('name'), '规格名')
        if name in seen:
            raise InputError(f'扩容规格重复 {name}')
        seen.add(name)
        capacity = obj(item.get('capacity'), '规格 capacity')
        zones = texts(item.get('zones'), '规格可开区')
        if not zones:
            raise InputError(f'规格 {name} 至少需要一个可开区')
        labels = mapping(item.get('labels', {}), '规格标签')
        taints = texts(item.get('taints', []), '规格污点')
        entries.append({
            'name': name,
            'capacity': dict(cpu=integer(capacity.get('cpu'), '规格 CPU', 1),
                             memory=integer(capacity.get('memory'), '规格内存', 1),
                             slots=integer(capacity.get('slots'), '规格槽位', 1)),
            'zones': zones,
            'price': integer(item.get('price'), '整机价格', 1),
            'max_count': integer(item.get('max_count'), '数量上限', 1, MAX_MACHINES),
            'labels': labels,
            'taints': taints,
        })
    if not entries or len(entries) > MAX_SKUS:
        raise InputError(f'请输入 1–{MAX_SKUS} 个扩容规格')
    delivery = integer(data.get('delivery_minute', 0), '交付分钟', 0, 10_080)
    cap = data.get('budget_cap')
    budget_cap = None if cap is None else integer(cap, '报价上限', 0)
    return dict(catalog=entries, delivery_minute=delivery, budget_cap=budget_cap)


def machine_node(sku, zone, sequence):
    """临时节点与既有节点同构，可直接进入既有的候选与放置核算。"""
    return {
        'name': f'rescue-{sku["name"]}-{sequence}',
        'uid': f'rescue-{sku["name"]}-{sequence}',
        'zone': zone,
        'capacity': dict(sku['capacity']),
        'labels': dict(sku['labels']),
        'taints': list(sku['taints']),
        'schedulable': True,
    }


def augmented_snapshot(snapshot, nodes):
    return Snapshot(dict(snapshot.data, nodes=sorted(snapshot.data['nodes'] + nodes,
                                                     key=lambda node: node['name'])))


def plan_nodes(plan, catalog):
    by_name = {sku['name']: sku for sku in catalog}
    nodes, sequence = [], {}
    for line in plan:
        sku = by_name[line['sku']]
        sequence.setdefault(line['sku'], 0)
        for _ in range(line['count']):
            sequence[line['sku']] += 1
            nodes.append(machine_node(sku, line['zone'], sequence[line['sku']]))
    return nodes


def can_place(snapshot, moving, reserves):
    """复用逐个放置策略：临时节点同样要满足卷区、污点、选择器与三维承载。"""
    branch = State.from_snapshot(snapshot, set())
    targets = {replica.node for replica in moving.values()}
    branch.drained = set(targets)
    for key in moving:
        del branch.replicas[key]
    _, blocker = assign(snapshot, branch, moving, reserves)
    return blocker is None


def search(snapshot, moving, catalog, reserves):
    """在数量上限内枚举整机组合，返回按报价排序的全部可行方案（有界）。"""
    machines = [(sku, zone) for sku in catalog for zone in sku['zones']]
    prices = {sku['name']: sku['price'] for sku in catalog}
    feasible, tried, cap_hit = [], 0, False

    def walk(position, counts, composition):
        nonlocal tried, cap_hit
        if tried >= MAX_TRIES:
            return
        total_count = sum(counts.values())
        if position == len(machines):
            if total_count == 0:
                return
            tried += 1
            nodes = plan_nodes(composition, catalog)
            if can_place(augmented_snapshot(snapshot, nodes), moving, reserves):
                cost = sum(line['count'] * prices[line['sku']] for line in composition)
                feasible.append(dict(cost=cost, machine_count=total_count,
                                     composition=sorted(composition, key=lambda line: (line['sku'], line['zone'])),
                                     nodes=nodes))
            return
        sku, zone = machines[position]
        upper = min(sku['max_count'] - counts.get(sku['name'], 0), MAX_MACHINES - total_count)
        for count in range(upper + 1):
            if count:
                counts[sku['name']] = counts.get(sku['name'], 0) + count
                composition.append(dict(sku=sku['name'], zone=zone, count=count))
            walk(position + 1, counts, composition)
            if count:
                counts[sku['name']] -= count
                composition.pop()
            if tried >= MAX_TRIES:
                cap_hit = True
                return

    walk(0, {}, [])
    if cap_hit:
        raise InputError('扩容目录组合超过可枚举上限，请收窄规格或数量上限')

    def ranking(item):
        return (item['cost'], item['machine_count'],
                tuple((line['sku'], line['zone'], line['count']) for line in item['composition']))

    return sorted(feasible, key=ranking)


def deficit_quote(snapshot, moving, catalog, reserves):
    """演示“缺口相加”的申请：只看总量选一台最便宜且装得下的规格。"""
    demand = total([request(replica.pod) for replica in moving.values()])
    choice = None
    for sku in sorted(catalog, key=lambda item: (item['price'], item['name'])):
        cap = Resources(**sku['capacity'])
        if cap.cpu >= demand.cpu and cap.memory >= demand.memory and cap.slots >= demand.slots:
            choice = sku
            break
    result = dict(demand=dict(cpu=demand.cpu, memory=demand.memory, slots=demand.slots), sku=None,
                  cost=None, zones=[], feasible=False, blockers=[])
    if choice is None:
        result['blockers'].append(dict(code='no_sku_capacity'))
        return result
    result['sku'] = choice['name']
    result['cost'] = choice['price']
    result['zones'] = list(choice['zones'])
    blockers = []
    for zone in choice['zones']:
        nodes = plan_nodes([dict(sku=choice['name'], zone=zone, count=1)], catalog)
        wide = augmented_snapshot(snapshot, nodes)
        branch = State.from_snapshot(wide, set())
        branch.drained = {replica.node for replica in moving.values()}
        for key in moving:
            del branch.replicas[key]
        _, blocker = assign(wide, branch, moving, reserves)
        if blocker is None:
            result['feasible'] = True
        else:
            reasons = next(row['reasons'] for row in blocker['candidates']
                           if row['node'] == nodes[0]['name'])
            blockers.append(dict(code='not_feasible', zone=zone, pod=blocker['pod'], reasons=reasons))
    result['blockers'] = blockers
    return result


def feasibility_diagnosis(snapshot, moving, catalog):
    """目录本身无法满足时，指出是卷区可达还是区内规格上限造成的硬缺口。"""
    nodes = snapshot.by('nodes')
    volumes = snapshot.by('volumes')
    zone_demand, zone_supply = {}, {}
    for zone in {node['zone'] for node in nodes.values()} | {zone for sku in catalog for zone in sku['zones']}:
        zone_demand[zone] = Resources()
        zone_supply[zone] = Resources()
    locked = []
    for key, replica in sorted(moving.items()):
        pod = replica.pod
        allowed = sorted({zone for name in pod['volumes'] for zone in volumes[f'{pod["namespace"]}/{name}']['zones']})
        if pod['volumes']:
            entry = dict(pod=key, zones=allowed)
            if len(allowed) == 1:
                zone_demand[allowed[0]] += request(pod)
                locked.append(entry)
                continue
        for zone in zone_demand:
            zone_demand[zone] += request(pod)
    for sku in catalog:
        pack = Resources(**sku['capacity'])
        for zone in sku['zones']:
            zone_supply[zone] += Resources(pack.cpu * sku['max_count'], pack.memory * sku['max_count'],
                                           pack.slots * sku['max_count'])
    zones = []
    for zone in sorted(zone_demand):
        need, supply = zone_demand[zone], zone_supply[zone]
        missing = {kind: value for kind, value in
                   (('cpu', need.cpu - supply.cpu), ('memory', need.memory - supply.memory),
                    ('slots', need.slots - supply.slots)) if value > 0}
        zones.append(dict(zone=zone, need=dict(cpu=need.cpu, memory=need.memory, slots=need.slots),
                          catalog_max=dict(cpu=supply.cpu, memory=supply.memory, slots=supply.slots),
                          missing=missing))
    return dict(volume_locked=locked, zones=zones)


def blocked_wave(snapshot, waves, stress):
    """推进到第一个阻断波，返回该波时刻的状态与待迁集合；非容量阻断不可救援。"""
    state = State.from_snapshot(snapshot, stress['offline'])
    reserves = scenario.reservations(stress)
    record = None
    for index, wave in enumerate(waves, start=1):
        state, record = rehearse(snapshot, state, wave, reserves)
        record['index'] = index
        if record['status'] == 'blocked':
            break
    if record is None or record['status'] != 'blocked':
        return None
    if record['blocker']['code'] not in PLACEMENT_BLOCKERS:
        return dict(non_capacity=record['blocker'], wave=record)
    moving, blocker = moving_targets(state, set(record['nodes']))
    if blocker:
        return dict(non_capacity=blocker, wave=record)
    return dict(state=state, wave=record, moving=moving, reserves=reserves)


def plan_payload(plan, catalog):
    prices = {sku['name']: sku['price'] for sku in catalog}
    machines = [dict(sku=line['sku'], zone=line['zone'], count=line['count'],
                     unit_price=prices[line['sku']], subtotal=line['count'] * prices[line['sku']])
                for line in plan['composition']]
    return dict(cost=plan['cost'], machine_count=plan['machine_count'], machines=machines)


def verify(snapshot, waves, stress, nodes, blocked_index):
    """把建议临时节点并入快照后重放原方案，确认原定波次能够走完。"""
    widened = augmented_snapshot(snapshot, nodes)
    result = simulate(widened, waves, stress)
    rescue_moves = [move for wave_row in result['waves'] for move in wave_row.get('moves', [])
                    if move['to_node'] in {node['name'] for node in nodes}]
    return dict(status=result['status'], end_minute=result['end_minute'],
                blocked_wave=blocked_index, rescue_moves=rescue_moves,
                waves=[dict(index=row['index'], status=row['status']) for row in result['waves']])


def plan(snapshot, waves, stress, catalog_doc):
    catalog = catalog_doc['catalog']
    base = blocked_wave(snapshot, waves, stress)
    if base is None:
        return dict(status='not_blocked', reason='原方案未发生阻断，无需扩容救援')
    if 'non_capacity' in base:
        return dict(status='not_applicable', blocker=base['non_capacity'],
                    reason='该阻断不是容量放置问题，扩容节点无法解除')
    record, moving, reserves = base['wave'], base['moving'], base['reserves']
    blocked_index = record['index']
    answer = dict(status=None, wave=blocked_index, minute=record['minute'],
                  moving=sorted(moving),
                  deficit_quote=deficit_quote(snapshot, moving, catalog, reserves))

    if catalog_doc['delivery_minute'] > record['minute']:
        answer.update(status='catalog_infeasible',
                      reason='交付时刻晚于阻断波开始，目录无法在窗口内一次到位',
                      diagnosis=dict(code='delivery_too_late', delivery_minute=catalog_doc['delivery_minute'],
                                     wave_minute=record['minute']))
        return answer

    plans = search(snapshot, moving, catalog, reserves)
    if not plans:
        answer.update(status='catalog_infeasible',
                      reason='目录各规格的可开区与数量上限无法容纳本波全部 Pod',
                      diagnosis=feasibility_diagnosis(snapshot, moving, catalog))
        return answer

    cheapest = plans[0]
    # 备选只保留不同报价点，让值班人直接看到价差；同价的不同开区方案不重复列出。
    alternatives = []
    for item in plans[1:]:
        if item['cost'] == cheapest['cost'] or any(item['cost'] == alt['cost'] for alt in alternatives):
            continue
        alternatives.append(plan_payload(item, catalog) | dict(price_delta=item['cost'] - cheapest['cost']))
        if len(alternatives) == ALTERNATIVES:
            break
    quote = plan_payload(cheapest, catalog)
    cap = catalog_doc['budget_cap']
    over = cap is not None and cheapest['cost'] > cap
    answer.update(status='over_quota' if over else 'feasible',
                  recommendation=quote,
                  rescue_nodes=cheapest['nodes'],
                  alternatives=alternatives,
                  budget=(None if cap is None else
                          dict(cap=cap, remaining=cap - cheapest['cost'], exceeded=max(0, cheapest['cost'] - cap))),
                  verification=verify(snapshot, waves, stress, cheapest['nodes'], blocked_index))
    return answer
