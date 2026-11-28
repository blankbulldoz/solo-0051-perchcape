"""CSI 驱动挂载上限、区域解绑并发与独占卷的离线模型。

输入全部缺省时，``Policy`` 不启用任何存储限制，调度结果与仅按卷区的
既有行为保持一致。运行态 :class:`StorageState` 用离散分钟事件模拟
挂载/解绑，:class:`PlacementView` 在整波试算期间提供假设性的槽位视图。
"""
from dataclasses import dataclass, field
from copy import deepcopy

from .errors import InputError
from .fields import identity, integer, obj
from .volumes import key_of


@dataclass(frozen=True)
class DriverPolicy:
    name: str
    attach_minutes: int = 0
    detach_minutes: int = 0


@dataclass(frozen=True)
class Policy:
    drivers: dict
    zones: dict
    active: bool

    def attach_minutes(self, driver):
        entry = self.drivers.get(driver)
        return 0 if entry is None else entry.attach_minutes

    def detach_minutes(self, driver):
        entry = self.drivers.get(driver)
        return 0 if entry is None else entry.detach_minutes

    def detach_concurrency(self, zone):
        return self.zones.get(zone)


def _read_drivers(storage):
    raw = storage.get('drivers', [])
    if isinstance(raw, dict):
        # 归一化后的存档形式：name -> 策略。
        drivers = {}
        for name, entry in sorted(raw.items()):
            parsed = obj(entry, '存储驱动')
            drivers[name] = dict(
                name=name,
                attach_minutes=integer(parsed.get('attach_minutes', 0), '驱动挂载分钟', 0, 10_080),
                detach_minutes=integer(parsed.get('detach_minutes', 0), '驱动解绑分钟', 0, 10_080))
        return drivers
    if not isinstance(raw, list):
        raise InputError('存储驱动必须是数组')
    drivers = {}
    for value in raw:
        entry = obj(value, '存储驱动')
        name = identity(entry.get('name'), '驱动名')
        if name in drivers:
            raise InputError(f'存储驱动重复 {name}')
        drivers[name] = dict(
            name=name,
            attach_minutes=integer(entry.get('attach_minutes', 0), '驱动挂载分钟', 0, 10_080),
            detach_minutes=integer(entry.get('detach_minutes', 0), '驱动解绑分钟', 0, 10_080))
    return dict(sorted(drivers.items()))


def _read_zone_limits(storage):
    limits = {}
    for zone, value in obj(storage.get('zone_detach_limits', {}), '区域解绑并发').items():
        limits[identity(zone, '区域名')] = integer(value, f'区域 {zone} 解绑并发', 1)
    return dict(sorted(limits.items()))


def read(raw):
    """归一化为可进入快照摘要的普通字典；无任何策略时省略键。"""
    storage = obj(raw, '存储策略') if raw is not None else {}
    drivers = _read_drivers(storage)
    zones = _read_zone_limits(storage)
    return dict(drivers=drivers, zone_detach_limits=zones)


def policy(normalized):
    drivers = {name: DriverPolicy(name, entry['attach_minutes'], entry['detach_minutes'])
               for name, entry in normalized['drivers'].items()}
    zones = dict(normalized['zone_detach_limits'])
    return Policy(drivers, zones, bool(drivers or zones))


def is_active(normalized):
    return bool(normalized['drivers'] or normalized['zone_detach_limits'])


def validate(snapshot, policy):
    """快照与存储策略之间的交叉引用与初始挂载合法性。"""
    volumes = snapshot.by('volumes')
    nodes = snapshot.by('nodes')
    known_drivers = set(policy.drivers)
    known_zones = {node['zone'] for node in nodes.values()}
    for volume in volumes.values():
        driver = volume.get('driver')
        if driver is not None and policy.active and driver not in known_drivers:
            raise InputError(f'卷 {key_of(volume)} 引用了未知驱动 {driver}')
    for zone in policy.zones:
        if zone not in known_zones:
            raise InputError(f'区域解绑并发引用了未知区域 {zone}')
    attached = {}
    for pod in snapshot.data['pods']:
        node_name = pod['node']
        for name in pod['volumes']:
            volume = volumes[f'{pod["namespace"]}/{name}']
            driver = volume.get('driver')
            if driver is None:
                continue
            attached.setdefault((node_name, driver), set()).add(key_of(volume))
    for (node_name, driver), volume_keys in attached.items():
        limit = nodes[node_name].get('mount_limits', {}).get(driver)
        if limit is None:
            raise InputError(f'节点 {node_name} 缺少驱动 {driver} 的挂载上限，却已挂载卷')
        if limit < len(volume_keys):
            raise InputError(f'节点 {node_name} 上驱动 {driver} 的初始挂载数超过上限')
    placements = {}
    for pod in snapshot.data['pods']:
        for name in pod['volumes']:
            vkey = f'{pod["namespace"]}/{name}'
            if volumes[vkey].get('access') == 'exclusive':
                placements.setdefault(vkey, set()).add(pod['node'])
    for vkey, node_names in placements.items():
        if len(node_names) > 1:
            raise InputError(f'独占卷 {vkey} 不能同时挂载在多个节点上')


@dataclass
class _Job:
    volume: str
    zone: str
    driver: str
    finish: int
    kind: str           # attach / detach / detach_wait
    node: str


@dataclass
class StorageState:
    """挂载位置、每节点每驱动槽位占用和区域解绑队列。"""

    policy: Policy
    nodes: dict
    volumes: dict
    minute: int = 0
    attached: dict = field(default_factory=dict)          # volume -> node
    jobs: list = field(default_factory=list)
    log: list = field(default_factory=list)               # 已完成的挂载/解绑事件

    @classmethod
    def from_snapshot(cls, snapshot):
        state = cls(policy(snapshot.storage), snapshot.by('nodes'), snapshot.by('volumes'))
        for pod in snapshot.data['pods']:
            for name in pod['volumes']:
                vkey = f'{pod["namespace"]}/{name}'
                state.attached[vkey] = pod['node']
        return state

    @property
    def active(self):
        return self.policy.active

    def driver_of(self, vkey):
        return self.volumes[vkey].get('driver')

    def mount_limit(self, node_name, driver):
        if driver is None:
            return None
        return self.nodes[node_name].get('mount_limits', {}).get(driver)

    def zone_of(self, node_name):
        return self.nodes[node_name]['zone']

    def mounted_drivers(self, node_name):
        counts = {}
        for vkey, host in self.attached.items():
            if host == node_name:
                driver = self.driver_of(vkey)
                if driver is not None:
                    counts[driver] = counts.get(driver, 0) + 1
        return dict(sorted(counts.items()))

    # ---- 时间推进 ------------------------------------------------------

    def advance(self, minute):
        if minute < self.minute:
            raise ValueError('存储时间不能回退')
        events = []
        for job in sorted((job for job in self.jobs if job.kind != 'detach_wait'
                           and job.finish <= minute),
                          key=lambda job: (job.finish, job.kind, job.volume)):
            self.jobs.remove(job)
            if job.kind == 'detach':
                if self.attached.get(job.volume) == job.node:
                    del self.attached[job.volume]
            else:
                self.attached[job.volume] = job.node
            events.append(dict(volume=job.volume, driver=job.driver, node=job.node,
                               kind=job.kind, minute=job.finish))
        self.minute = minute
        self._pump_detach()
        self.log.extend(events)
        return events

    def _active_detach_count(self, zone):
        return sum(1 for job in self.jobs if job.kind == 'detach' and job.zone == zone)

    def _pump_detach(self):
        for job in list(self.jobs):
            if job.kind != 'detach_wait':
                continue
            limit = self.policy.detach_concurrency(job.zone)
            if limit is None or self._active_detach_count(job.zone) < limit:
                duration = self.policy.detach_minutes(job.driver)
                job.kind = 'detach'
                job.finish = self.minute + duration
        # 刚补位的解绑如果零耗时，立即完成。
        for job in list(self.jobs):
            if job.kind == 'detach' and job.finish <= self.minute:
                self.jobs.remove(job)
                if self.attached.get(job.volume) == job.node:
                    del self.attached[job.volume]
                self.log.append(dict(volume=job.volume, driver=job.driver, node=job.node,
                                     kind='detach', minute=self.minute))

    def next_event_minute(self):
        finishes = [job.finish for job in self.jobs if job.kind != 'detach_wait']
        return min(finishes) if finishes else None

    # ---- 作业入队 ------------------------------------------------------

    def enqueue_detach(self, vkey, host):
        driver = self.driver_of(vkey)
        zone = self.zone_of(host)
        duration = self.policy.detach_minutes(driver)
        limit = self.policy.detach_concurrency(zone)
        if duration == 0 and limit is None:
            if self.attached.get(vkey) == host:
                del self.attached[vkey]
            self.log.append(dict(volume=vkey, driver=driver, node=host,
                                 kind='detach', minute=self.minute))
            return
        job = _Job(vkey, zone, driver, self.minute + duration, 'detach', host)
        if limit is not None and self._active_detach_count(zone) >= limit:
            job.kind = 'detach_wait'
            job.finish = None
        self.jobs.append(job)
        self._pump_detach()

    def enqueue_attach(self, vkey, node_name):
        driver = self.driver_of(vkey)
        finish = self.minute + self.policy.attach_minutes(driver)
        self.jobs.append(_Job(vkey, self.zone_of(node_name), driver, finish, 'attach', node_name))
        return finish

    def pending_detach(self, vkey):
        return any(job.volume == vkey and job.kind in ('detach', 'detach_wait') for job in self.jobs)

    def attaching(self):
        """正在挂载途中（尚未完成）的卷及其目标节点。"""
        return {job.volume: job.node for job in self.jobs if job.kind == 'attach'}

    def release_targets(self, targets):
        """整波试算前，先为目标节点上已挂载的卷发起解绑。

        独占卷因此会进入解绑队列，等待中的副本随后可在解绑完成事件上重试。
        共享卷在目标节点上空出的驱动槽位同样以解绑事件为准。仍在挂载途中的卷
        由既有挂载作业负责，不能重复发起解绑；若挂载目标正是本波撤离节点，则
        撤销该挂载作业，让卷回到未挂载状态等待重新落位。
        """
        for job in list(self.jobs):
            if job.kind == 'attach' and job.node in targets:
                self.jobs.remove(job)
        in_flight = set(self.attaching())
        for vkey, host in sorted(self.attached.items()):
            if host in targets and vkey not in in_flight and not self.pending_detach(vkey):
                self.enqueue_detach(vkey, host)

    def checkpoint(self):
        return deepcopy((self.minute, self.attached, self.jobs, self.log))

    def restore(self, token):
        self.minute, self.attached, self.jobs, self.log = deepcopy(token)

    def view(self, targets=frozenset()):
        return PlacementView(self, targets)


class PlacementView:
    """整波试算期间的假设挂载视图，提交前不修改真实存储状态。"""

    def __init__(self, state, targets=frozenset()):
        self.state = state
        self.targets = set(targets)
        # 假设的当前位置：已挂载、在途挂载或本波即将挂载到的节点。
        self.locations = dict(state.attached)
        self.locations.update(state.attaching())
        self.relocating = {}        # volume -> (origin, target)，独占卷迁移
        self.plan = []              # (volume, target, driver)

    def _host(self, vkey):
        if vkey in self.relocating:
            return self.relocating[vkey][1]
        return self.locations.get(vkey)

    def _driver_volumes(self, node_name, driver):
        result = set()
        for vkey, host in self.locations.items():
            if host == node_name and self.state.driver_of(vkey) == driver:
                result.add(vkey)
        for vkey, (origin, target) in self.relocating.items():
            if self.state.driver_of(vkey) != driver:
                continue
            if target == node_name:
                result.add(vkey)
            elif origin == node_name and vkey not in result:
                # 迁移中的独占卷仍占原节点槽位，直到解绑完成（提交时才入队）。
                result.add(vkey)
        return result

    def evaluate(self, pod, node):
        """返回 (eligible, temporary, reasons)；temporary 表示等待后可能解除。"""
        reasons = []
        temporary = False
        node_name = node['name']
        in_flight = self.state.attaching()
        for name in pod['volumes']:
            vkey = f'{pod["namespace"]}/{name}'
            volume = self.state.volumes[vkey]
            driver = self.state.driver_of(vkey)
            host = self._host(vkey)
            if host == node_name:
                continue
            if volume.get('access') == 'exclusive' and host is not None:
                leaving = host in self.targets or self.state.pending_detach(vkey)
                # 在途挂载的目标只有等挂载作业完成才能使用。
                if vkey in in_flight:
                    leaving = True
                reasons.append(dict(code='exclusive_detach', volume=vkey, node=host,
                                    temporary=leaving))
                if leaving:
                    temporary = True
                continue
            if driver is None:
                continue
            limit = self.state.mount_limit(node_name, driver)
            if limit is None:
                reasons.append(dict(code='driver_unavailable', driver=driver, node=node_name))
                continue
            used = self._driver_volumes(node_name, driver)
            if len(used) >= limit:
                reasons.append(dict(code='mount_slots', driver=driver, node=node_name,
                                    limit=limit, temporary=True))
                temporary = True
        return not reasons, temporary, reasons

    def stage(self, pod, node_name):
        """记录一个拟议落位；同一附件被多个 Pod 使用时只占一份。"""
        for name in pod['volumes']:
            vkey = f'{pod["namespace"]}/{name}'
            host = self._host(vkey)
            if host == node_name:
                continue
            volume = self.state.volumes[vkey]
            driver = self.state.driver_of(vkey)
            if volume.get('access') == 'exclusive' and self.state.attached.get(vkey) is not None:
                self.relocating[vkey] = (self.state.attached[vkey], node_name)
            self.locations[vkey] = node_name
            if not any(planned[0] == vkey for planned in self.plan):
                self.plan.append((vkey, node_name, driver))

    def commit(self):
        """提交本波：目标节点的解绑已在试算前入队，这里只登记新挂载。"""
        attach_finish = {}
        for vkey, target, driver in self.plan:
            attach_finish[vkey] = self.state.enqueue_attach(vkey, target)
        return attach_finish

    def exclusive_waits(self):
        rows = []
        for vkey, (origin, target) in sorted(self.relocating.items()):
            rows.append(dict(volume=vkey, from_node=origin, to_node=target,
                             driver=self.state.driver_of(vkey),
                             waiting=self.state.pending_detach(vkey)))
        return rows
