# 交接：两班次同名节点、同剩余容量下的带卷 Pod 撤离分歧

## 一句话结论

两班次的**节点同名、容量核对值逐节点完全相同**，分歧与容量无关。真正决定落位的是
`inspect` 候选评估里的两条**硬约束观测**——`volume_zone`（卷可达区）与 `taints`（未容忍污点）。
班次 B 让原落位 node-b **同时**被这两条约束否决；任一条单独撤回都修不好，必须两条一起撤回，
node-b 才恢复合格，落位才回到原样。节点 UID 变化（同名复建）和无关标签变化不影响这份维护案。

---

## 1. 现象

同一个带卷 Pod `ns/vol-pod`（挂卷 `ns/v1`，无 toleration，selector 要求 `pool=shore`），
从原机 `node-a` 撤离：

| 快照 | 卷 `ns/v1` 可达区 | node-b 污点 | node-b 候选 | 预演落位 |
| --- | --- | --- | --- | --- |
| A（基线） | east, west | 无 | 合格 | **node-b** |
| B（分歧） | 仅 west | `dedicated` | 不合格（`taints` + `volume_zone`） | **node-c** |

拓扑（关键：node-b 与原机 node-a 同在 **east**，备选 node-c 在 **west**）：

```
node-a  east  2000/2000/4   撤离目标，撤离后 node_closed
node-b  east  2000/2000/4   原落位，余量最小 → 放置器在合格节点中优先选它
node-c  west  4000/4000/8   备选，余量最大
```

放置规则（`perchcape/placement.py`）：在全部合格节点里，按可用量
`(free.memory, free.cpu, free.slots, name)` 取最小。node-b 余量比 node-c 小，
所以只要 node-b 合格就一定落 node-b；node-b 一旦不合格，只剩 node-c，落 node-c。

**容量核对值（inspect 的 `free`，所有变体逐节点完全相同，证明分歧不来自容量）：**

```
node-a: cpu=1500 memory=1500 slots=3
node-b: cpu=2000 memory=2000 slots=4
node-c: cpu=4000 memory=4000 slots=8
```

污点和卷区都不进入容量算式（`perchcape/capacity.py` 只算 limit−used−reserve），
它们只在 `perchcape/candidates.py` 里作为独立的否决原因出现。

## 2. 在三个现有入口上重建

| 入口 | 看到的证据 |
| --- | --- |
| `POST snapshots`（导入/冻结） | A、B 得到不同内容摘要；重复提交同一输入返回同一 id（证据幂等） |
| `POST inspect`（候选） | 两班次 `free` 完全一致；B 的 node-b 候选 `eligible=false`，原因 `['taints','volume_zone']`；node-c 始终合格 |
| `POST rehearsals`（预演） | 同一波 `[{"nodes":["node-a"]}]`，A 落 node-b，B 落 node-c |

## 3. 受控对照：哪一项观测真正决定分歧

对 B 逐项撤回 / 单独施加（其它字段不动，容量始终相同）：

| 变体 | 卷区 | node-b 污点 | node-b 否决原因 | 落位 | 恢复原落位? |
| --- | --- | --- | --- | --- | --- |
| A 基线 | east+west | 无 | — | node-b | — |
| B 分歧 | west | dedicated | taints + volume_zone | node-c | 否 |
| 仅撤回卷区 | east+west | dedicated | taints | node-c | **否（单撤修不好）** |
| 仅撤回污点 | west | 无 | volume_zone | node-c | **否（单撤修不好）** |
| 两项都撤回 | east+west | 无 | — | node-b | **是** |
| 只动卷区（无污点） | west | 无 | volume_zone | node-c | 卷区单独即充分 |
| 只加污点（卷不动） | east+west | dedicated | taints | node-c | 污点单独即充分 |

读法：

- 两条约束是 **AND 门**：node-b 必须同时满足「污点被容忍」且「区在卷可达列表内」才合格。
- **单独撤回任何一项都修不好**（题面硬性要求），因为另一项仍独立否决 node-b。
- **充分条件**：只施加卷区收紧、或只施加污点，都足以把落位从 node-b 翻到 node-c。
- **足以恢复原落位 node-b 的条件组合**：把卷区改回包含 east **并且** 移除 node-b 的 dedicated 污点
  （即两项同时撤回）。没有更小组合能恢复。
- 因此“真正决定分歧的观测”不是容量，而是 node-b 上同时出现的 **卷可达区收紧** 与 **未容忍污点**
  这两条候选否决项；容量、预算均为旁观量（预算固定 0% 下限，从不阻断）。

## 4. 同名复建 vs 原实例普通变更（compare 入口）

`perchcape/difference.py` 按同 key 下 UID 是否变化区分：

- **普通变更 `changed`**：node-b 在 A→B 间 UID 不变，只多了污点 → `changed`。
  node-c 加一个 selector 根本不读取的标签（`rack=r7`）也属此类。
- **同名复建 `replaced`**：node-c 名字不变但 UID 换成 `uid-node-c-rebuilt` → `replaced`。

## 5. 看似有影响、实际不改变这份维护案的差异（红鲱鱼）

| 差异 | compare 判定 | 落位 | 为什么无关 |
| --- | --- | --- | --- |
| 剩余容量核对值 | 无差异 | — | A/B 逐节点 `free` 完全相同 |
| node-c 同名复建（换 UID） | replaced | 仍 node-c | 放置只看 name/zone/labels/taints/capacity，不读节点 UID |
| node-c 加无关标签 `rack=r7` | changed | 仍 node-c | Pod 的 `node_selector` 只要求 `pool=shore`，不读 rack |
| 维护预算 | 无差异 | — | 固定 `min_available=0%`，单副本撤离恒过预算 |

## 6. 复跑方式

```bash
# 进程内，走与 HTTP 完全相同的 API.route 生产代码路径（20 项断言）
python3 -I handoff/reproduce.py

# 真实 HTTP 服务 + urllib，经 /api/perchcape/ 网络入口复算
python3 -I handoff/http_check.py

# 回归：内置 11 项主流程检查不受影响
python3 -m perchcape --quick all
```

文件：

- `handoff/scenario.py` —— 两个班次快照与全部受控/红鲱鱼变体（最小 Schema 1 数据）。
- `handoff/reproduce.py` —— 三入口 + compare 的断言式对照，退出码非 0 即回归。
- `handoff/http_check.py` —— 生产 HTTP 入口的同现象复算。
