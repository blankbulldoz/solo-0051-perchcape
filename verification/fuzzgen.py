"""确定性随机实例生成器，扩大独立证据的规模与资源条件覆盖。

与手写 fixture 不同，这里用固定种子批量生成小规格整波实例：
节点 3–7 个、待迁托管 Pod 2–8 个，随机的 CPU/内存/槽位形状、卷区、
node_selector、污点与压力预留。每个实例都同时交给穷举器与生产贪心，
交叉核对两者在“可行/无解”结论上是否一致；不一致时必须能被解释为
贪心遗漏（穷举 feasible 而贪心 blocked），反向冲突（穷举 infeasible
而贪心成功）属于提交/实现错误。

随机源全部来自固定种子，结果可重复运行。
"""
from __future__ import annotations

import random

ZONES = ['zone-a', 'zone-b', 'zone-c']
CPU_CHOICES = (200, 350, 500, 700, 900)
MEM_CHOICES = (128, 256, 512, 768, 1024, 1536)


def _node(index, rng):
    zone = ZONES[rng.randrange(len(ZONES))]
    node = {
        'name': f'n{index:02d}', 'uid': f'uid-n{index:02d}', 'zone': zone,
        'capacity': {
            'cpu': rng.choice((1000, 1500, 2000, 3000, 4000)),
            'memory': rng.choice((1024, 2048, 4096, 6144, 8192)),
            'slots': rng.choice((1, 2, 3, 4, 6, 8)),
        },
        'labels': {'pool': 'verify'}, 'taints': [], 'schedulable': True,
    }
    if rng.random() < 0.18:
        node['taints'] = ['dedicated']
    if rng.random() < 0.10:
        node['schedulable'] = False
    return node


def _pod(index, node_name, rng, volumes):
    cpu = rng.choice(CPU_CHOICES)
    memory = rng.choice(MEM_CHOICES)
    pod = {
        'name': f'p{index:02d}', 'namespace': 'fuzz', 'uid': f'uid-p{index:02d}',
        'node': node_name, 'owner': f'wl{index:02d}', 'mode': 'managed',
        'ready': True, 'labels': {'app': f'wl{index:02d}'},
        'request': {'cpu': cpu, 'memory': memory},
        'node_selector': {}, 'tolerations': [], 'volumes': [],
    }
    if rng.random() < 0.22 and volumes:
        volume = rng.choice(volumes)
        pod['volumes'] = [volume['name']]
    if rng.random() < 0.15:
        pod['tolerations'] = ['dedicated']
    return pod


def build_instance(seed):
    """生成一个自洽的整波实例，返回 (snapshot, targets, pressure)。"""
    rng = random.Random(seed)
    node_count = rng.randint(3, 7)
    nodes = [_node(i, rng) for i in range(node_count)]
    # 第一个节点固定为撤离目标，保证它存在且可调度。
    nodes[0]['schedulable'] = True
    nodes[0]['taints'] = []
    target = nodes[0]['name']

    volumes = [
        {'namespace': 'fuzz', 'name': 'v-a', 'zones': ['zone-a']},
        {'namespace': 'fuzz', 'name': 'v-ab', 'zones': ['zone-a', 'zone-b']},
    ]
    pod_count = rng.randint(2, 8)
    pods = [_pod(i, target, rng, volumes) for i in range(pod_count)]
    workloads = [{'namespace': 'fuzz', 'name': f'wl{i:02d}', 'desired': 1, 'warmup': 1}
                 for i in range(pod_count)]
    budgets = [{'namespace': 'fuzz', 'name': 'loose',
                'selector': {'app': pods[0]['labels']['app']}, 'max_unavailable': 100}]

    pressure = {'offline': [], 'reserves': {}}
    schedulable = [n for n in nodes if n['schedulable'] and n['name'] != target]
    if schedulable and rng.random() < 0.30:
        chosen = rng.choice(schedulable)
        pressure['reserves'][chosen['name']] = {
            'cpu': rng.choice((0, 300, 600)), 'memory': rng.choice((0, 512, 1024)),
            'slots': 0}

    snapshot = {
        'schema': 1, 'label': f'fuzz-{seed}',
        'nodes': nodes, 'workloads': workloads, 'pods': pods,
        'volumes': volumes, 'budgets': budgets,
    }
    return snapshot, [target], pressure
