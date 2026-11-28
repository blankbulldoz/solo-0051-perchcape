"""
两班次快照对照场景（Schema 1）。

拓扑（关键：node-b 与原机 node-a 同在 east，备选 node-c 在 west）：
    node-a  east  2000/2000/4   <- 带卷 Pod ns/vol-pod 的原机，维护波撤离目标（撤离后关闭）
    node-b  east  2000/2000/4   <- 原落位（基线 A 的替身落点），余量最小，故放置器优先
    node-c  west  4000/4000/8   <- 备选，余量最大

带卷 Pod ns/vol-pod 挂载卷 ns/v1，node_selector 要求 pool=shore，无任何容忍。
所有变体的节点 capacity、已占用量完全一致，因此 inspect 的剩余容量核对值逐节点相同。

班次 A（基线）：卷 v1 可挂 east+west；node-b 无污点。                  -> 落 node-b
班次 B（分歧）：卷 v1 收紧为仅 west（node-b 在 east，被卷区否决）；
               node-b 同时新增 dedicated 污点（Pod 无容忍，被污点否决）。 -> 落 node-c
于是 node-b 在 B 中被两条彼此独立的硬约束同时否决，构成 AND 门。
"""

NODES = [
    {"name": "node-a", "uid": "uid-node-a", "zone": "east",
     "capacity": {"cpu": 2000, "memory": 2000, "slots": 4},
     "labels": {"pool": "shore"}, "taints": [], "schedulable": True},
    {"name": "node-b", "uid": "uid-node-b", "zone": "east",
     "capacity": {"cpu": 2000, "memory": 2000, "slots": 4},
     "labels": {"pool": "shore"}, "taints": [], "schedulable": True},
    {"name": "node-c", "uid": "uid-node-c", "zone": "west",
     "capacity": {"cpu": 4000, "memory": 4000, "slots": 8},
     "labels": {"pool": "shore"}, "taints": [], "schedulable": True},
]

WORKLOADS = [
    {"namespace": "ns", "name": "wl", "desired": 1, "warmup": 0},
]

PODS = [
    {"name": "vol-pod", "namespace": "ns", "uid": "uid-vol-pod", "node": "node-a",
     "owner": "wl", "mode": "managed", "ready": True,
     "labels": {"app": "wl"},
     "request": {"cpu": 500, "memory": 500},
     "node_selector": {"pool": "shore"}, "tolerations": [],
     "volumes": ["v1"]},
]

# 预算恒为 0% 下限：单副本撤离永远过预算，保证分歧只来自候选/放置，而非预算。
BUDGETS = [
    {"namespace": "ns", "name": "floor", "selector": {"app": "wl"}, "min_available": "0%"},
]

WAVES = [{"nodes": ["node-a"], "wait": 0}]
POD_KEY = "ns/vol-pod"


def snapshot(label, volume_zones, node_b_taints,
             node_c_uid="uid-node-c", node_c_labels=None):
    nodes = [dict(n) for n in NODES]
    nodes[1] = {**nodes[1], "taints": list(node_b_taints)}
    nodes[2] = {**nodes[2], "uid": node_c_uid}
    if node_c_labels is not None:
        nodes[2] = {**nodes[2], "labels": dict(node_c_labels)}
    return {
        "schema": 1,
        "label": label,
        "nodes": nodes,
        "workloads": [dict(w) for w in WORKLOADS],
        "pods": [dict(p) for p in PODS],
        "volumes": [{"namespace": "ns", "name": "v1", "zones": list(volume_zones)}],
        "budgets": [dict(b) for b in BUDGETS],
    }


# 班次 A（基线）：卷跨两区，node-b 干净
A = snapshot("A 班次 · 基线", ("east", "west"), ())

# 班次 B（分歧）：卷收紧到 west，且 node-b 加 dedicated 污点（两项同时出现）
B = snapshot("B 班次 · 卷区收紧+污点", ("west",), ("dedicated",))

# ---- 受控变体：逐项撤回 / 单独施加，定位充分与必要条件 ----
FIX_VOL = snapshot("B 仅撤回卷区（污点保留）", ("east", "west"), ("dedicated",))
FIX_TAINT = snapshot("B 仅撤回污点（卷区保留 west）", ("west",), ())
FIX_BOTH = snapshot("B 两项都撤回（=A）", ("east", "west"), ())

ONLY_VOL = snapshot("只动卷区（无污点）", ("west",), ())
ONLY_TAINT = snapshot("只加污点（卷区不动）", ("east", "west"), ("dedicated",))

# ---- 看似有影响、实际不改变本维护案的差异（红鲱鱼）----
# node-c 同名复建：仅 UID 改变，功能字段与 B 完全一致 -> compare 应判 replaced，但落位不变
B_RECREATED = snapshot("B + node-c 同名复建(换UID)", ("west",), ("dedicated",),
                       node_c_uid="uid-node-c-rebuilt")
# node-c 普通变更：加一个 Pod 选择器根本不读取的标签 -> compare 判 changed，落位不变
B_LABELED = snapshot("B + node-c 无关标签变更", ("west",), ("dedicated",),
                     node_c_labels={"pool": "shore", "rack": "r7"})
