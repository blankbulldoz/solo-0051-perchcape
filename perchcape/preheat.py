"""镜像预热安排与含拉取时间的回暖模拟。

模型边界：
- 层在一个区内任一节点存在即视为区内可复用；跨区拉取按区共享带宽串行计算。
- 同一节点对同一镜像的第二次准备，因层已在本节点缓存而近乎零成本。
- 预热只对真正承接替身的节点有意义；预热到其他空闲节点无法帮助卷区受限的替身。
"""
from copy import copy
from dataclasses import dataclass

from .errors import PullBlockedError
from .identity import scoped


@dataclass(frozen=True)
class ImageReplica:
    pod: dict
    node: str
    ready_at: int | None
    generation: int = 0
    image: str | None = None

    def ready(self, minute):
        return self.ready_at is not None and self.ready_at <= minute


class ImageState:
    """携带节点层缓存与区拉取队列的运行态。"""

    def __init__(self, replicas, offline, drained, minute, node_layers, image_layers,
                 throughput, node_zone, pipes):
        self.replicas = replicas
        self.offline = offline
        self.drained = drained
        self.minute = minute
        self.node_layers = node_layers
        self.image_layers = image_layers
        self.throughput = throughput
        self.node_zone = node_zone
        self.pipes = pipes

    @classmethod
    def from_snapshot(cls, snapshot, offline, facts):
        image_of = facts['workload_images']
        image_layers = {item['name']: set(item['layers']) for item in facts['images']}
        node_zone = {name: node['zone'] for name, node in snapshot.by('nodes').items()}
        node_layers = {name: set() for name in node_zone}
        for node, image_names in facts['caches'].items():
            for image in image_names:
                node_layers[node].update(image_layers[image])
        replicas = {}
        for pod in snapshot.data['pods']:
            image = image_of.get(f"{pod['namespace']}/{pod['owner']}") if pod['owner'] else None
            replicas[scoped(pod)] = ImageReplica(
                pod, pod['node'], 0 if pod['ready'] else None, image=image)
        pipes = ZonePipes(sorted(set(node_zone.values())))
        return cls(replicas, set(offline), set(), 0, node_layers, image_layers,
                   facts['throughput'], node_zone, pipes)

    def branch(self, targets):
        # 拉取队列随分支复制：未提交波次的试算不能污染已保留状态的区带宽时钟。
        pipes = ZonePipes(sorted(self.node_zone.values()))
        pipes.local_clock = dict(self.pipes.local_clock)
        pipes.cross_clock = dict(self.pipes.cross_clock)
        pipes.local_bytes = self.pipes.local_bytes
        pipes.cross_bytes = self.pipes.cross_bytes
        pipes.local_by_zone = dict(self.pipes.local_by_zone)
        pipes.cross_by_zone = dict(self.pipes.cross_by_zone)
        return ImageState(copy(self.replicas), self.offline, self.drained | set(targets), self.minute,
                          {name: set(layers) for name, layers in self.node_layers.items()},
                          self.image_layers, self.throughput, self.node_zone, pipes)

    def is_ready(self, replica):
        return replica.node not in self.offline and replica.ready(self.minute)

    def _zone_peers_have(self, layer, node_name, zone):
        return any(layer in layers and other != node_name
                   for other, layers in self.node_layers.items()
                   if self.node_zone[other] == zone)

    def missing_split(self, image, node_name, zone):
        """区分区内可复用的缺失层与必须跨区的缺失层。"""
        wanted = self.image_layers[image]
        local, cross = [], []
        for layer in sorted(wanted - self.node_layers[node_name]):
            (local if self._zone_peers_have(layer, node_name, zone) else cross).append(layer)
        return local, cross

    def pull(self, image, node_name, start_at, size_of, log):
        """在区级队列上拉取镜像缺失层，返回完成分钟；同时更新节点缓存。"""
        zone = self.node_zone[node_name]
        local_missing, cross_missing = self.missing_split(image, node_name, zone)
        finish = start_at
        for kind, missing, clock, rate, byte_counter, zone_counter in (
                ('local', local_missing, 'local_clock', 'local', 'local_bytes', 'local_by_zone'),
                ('cross', cross_missing, 'cross_clock', 'cross', 'cross_bytes', 'cross_by_zone')):
            if not missing:
                continue
            amount = sum(size_of[layer] for layer in missing)
            mbps = self.throughput[zone][rate]
            if mbps <= 0:
                code = 'no_local_throughput' if kind == 'local' else 'no_cross_throughput'
                raise PullBlockedError(code, zone, node_name, image, missing)
            begin = max(start_at, getattr(self.pipes, clock)[zone])
            setattr(self.pipes, clock, {**getattr(self.pipes, clock), zone: begin + amount / mbps})
            setattr(self.pipes, byte_counter, getattr(self.pipes, byte_counter) + amount)
            setattr(self.pipes, zone_counter,
                    {**getattr(self.pipes, zone_counter),
                     zone: getattr(self.pipes, zone_counter)[zone] + amount})
            finish = max(finish, getattr(self.pipes, clock)[zone])
            log.append(dict(kind=kind, zone=zone, node=node_name, image=image, layers=missing,
                            bytes_mib=amount, begin_minute=begin,
                            finish_minute=getattr(self.pipes, clock)[zone]))
        self.node_layers[node_name].update(self.image_layers[image])
        return finish


class ZonePipes:
    """区级串行拉取队列：区内与跨区各一条共享带宽。"""

    def __init__(self, zones):
        self.local_clock = dict.fromkeys(zones, 0)
        self.cross_clock = dict.fromkeys(zones, 0)
        self.cross_bytes = 0
        self.local_bytes = 0
        self.cross_by_zone = dict.fromkeys(zones, 0)
        self.local_by_zone = dict.fromkeys(zones, 0)
