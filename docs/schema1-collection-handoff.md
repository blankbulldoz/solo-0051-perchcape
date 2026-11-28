# 栖岬 Schema 1 采集交付说明

面向采集团队。变更采集器（或采集来源）前后，用本文档自查：同一批 Kubernetes 对象会不会因为采集器差异意外变成新快照；哪些观测必须另附证据才够做撤离审批。

文中所有命令均已在本仓库基线（`perchcape-1` 规约）上实测通过，从仓库根目录执行。

## 1. 快照同一性：什么算"同一批对象"

受理流程（`perchcape/snapshot.py`、`perchcape/canonical.py`）：

1. 逐字段校验并规范化：五个集合各自按键排序（`nodes` 按 `name`，其余按 `namespace/name`）；`taints`、`tolerations`、`volumes`（Pod 引用）、`zones` 字符串列表去重后排序；JSON 对象键序无关。
2. 对规范化内容计算 SHA-256，即快照 `id`。
3. 相同 `id` 是同一快照：重复提交返回相同档案，旧预演证据继续有效。任何语义差异都产生新 `id`，即新快照；历史预演永远绑定原输入 `id`，不能沿用到新快照。

推论：**记录顺序、列表顺序、键序不属于对象内容；其余每个字段都属于。** 采集器变更后判断"是否同一批对象"，只看规范化后的内容摘要，不看原始报文长什么样。

## 2. 字段契约

顶层：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `schema` | 整数 | 必须等于 `1` |
| `label` | 字符串 | 1–200 字符，非空 |
| `nodes` / `workloads` / `pods` / `volumes` / `budgets` | 数组 | 五个键都必须出现，可为空数组 |

`nodes`（键 = `name`，`uid` 全集合唯一）：

| 字段 | 类型 | 单位 / 约束 |
| --- | --- | --- |
| `name` | 字符串 | 1–200 字符，不含 `/` |
| `uid` | 字符串 | 1–200 字符；**每次采集必须重新读取**，不得沿用上次值 |
| `zone` | 字符串 | 1–200 字符 |
| `capacity.cpu` | 整数 | 毫核，0–1000000000 |
| `capacity.memory` | 整数 | MiB，0–1000000000 |
| `capacity.slots` | 整数 | Pod 槽位，0–1000000000 |
| `labels` | 对象 | 字符串→字符串，默认 `{}` |
| `taints` | 数组 | 字符串，去重，导入后排序，默认 `[]` |
| `schedulable` | 布尔 | 默认 `true` |

`workloads`（键 = `namespace/name`）：`desired` 整数 0–100000；`warmup` 整数 0–10080，单位分钟。

`pods`（键 = `namespace/name`，`uid` 全集合唯一）：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `namespace` / `name` / `uid` | 字符串 | 同节点契约 |
| `node` | 字符串 | 必须存在于 `nodes` |
| `owner` | 字符串或 `null` | `managed` 必填；必须存在于同命名空间 `workloads` |
| `mode` | 枚举 | `managed` / `daemon` / `pinned`，默认 `managed` |
| `ready` | 布尔 | **必填，无默认值** |
| `request.cpu` / `request.memory` | 整数 | 毫核 / MiB；每个 Pod 固定再占 1 个槽位 |
| `labels` / `node_selector` | 对象 | 默认 `{}` |
| `tolerations` / `volumes` | 数组 | 去重排序，默认 `[]`；`volumes` 每项必须存在于同命名空间 `volumes` |

`volumes`（键 = `namespace/name`）：`zones` 为非空字符串数组，去重排序。卷区是落位硬约束。

`budgets`（键 = `namespace/name`）：`selector` 对象必填（可为 `{}`，匹配同命名空间全部托管 Pod）；`min_available` 与 `max_unavailable` **恰好出现一个**，值为 `"N%"`（N 为 0–100）或整数 0–100000。

全局不变量（违反即 HTTP 400）：

- 每个集合内键唯一；`nodes` 之间、`pods` 之间的 `uid` 各自唯一。
- 引用完整：`pod.node` ∈ `nodes`；`pod.owner` ∈ 同命名空间 `workloads`；`pod.volumes` ⊆ 同命名空间 `volumes`。
- 整数必须是 JSON 整数：`600.0`、`"600m"`、`"720Mi"` 一律拒绝；布尔必须是 `true`/`false`，不接受字符串。
- 请求体 ≤ 2 MiB；单个字符串 ≤ 200 字符。

单位契约：CPU 一律毫核（1000 = 1 核），内存一律 MiB，等待与回暖一律分钟，百分比预算一律 `"66%"` 形式字符串。

## 3. 两个常见误会

### 3.1 误会一："重排了节点和 Pod 记录，算一次更新"

错。规范化阶段会把每个集合按键排序、把字符串列表去重排序，摘要是对规范化结果计算的。重排 `nodes`/`pods` 数组、重排 `taints` 列表、调整 `labels` 键序，得到的快照 `id` **完全相同**，不构成更新，不需要任何审批动作。采集器升级后若只是输出顺序变化，交付前用 §7-B 命令确认摘要等价即可。

实测：将 `examples/estuary.json` 的 `nodes`、`pods` 数组整体反转后导入，`id` 仍为 `debc029414e17abc…`（与原文档完全相同）。

### 3.2 误会二："同名对象重建，沿用上次采样即可"

错。对象身份是 `namespace/name`（节点是 `name`），对象实例是 `uid`。同名新 `uid` 在 `compare` 中报告为 `replaced`（同名复建），与 `added`/`removed`/`changed` 并列单列，并且产生新快照 `id`。采集器必须每次重新读取 `metadata.uid`：沿用旧 `uid` 会把一次真实重建伪装成"无变化"，让旧撤离结论看似仍然有效。

实测：`gull-ink` 的 `uid` 从 `node-gull-ink-1` 改为 `node-gull-ink-2`，导入成功但 `id` 变为 `b65f231893916fb1…`，`compare` 报告 `{"key": "gull-ink", "status": "replaced", "fields": {"uid": ["node-gull-ink-1", "node-gull-ink-2"]}}`。

## 4. 数量级抄错：导入成功 ≠ 结论有效

整数字段的合法范围是 0–1000000000，**抄错数量级不会被导入拦住**。把 720 MiB 写成 720000、把 600 毫核写成 600000，都能通过校验拿到 HTTP 200 和新快照 `id`。但容量算术已经改变，落位结论随之翻转——卷兼容节点尤其敏感：卷区是硬约束，兼容节点本来就少，请求膨胀后该区内没有节点放得下，整波从 `completed` 变成 `blocked/no_placement`。

实测（`estuary/beacon-0` 的 `request.memory` 从 720 改为 720000）：

- 导入：HTTP 200，新 `id`（`53a1641c2a9e2f1f…`）。
- 候选：6 个节点全部不可行（基线下 `gull-sand`、`heron-shale` 可行）。
- 波 1（撤离 `gull-ink`）：基线 `completed`，抄错版 `blocked`，阻断码 `no_placement`。

规则：**导入成功只证明格式合法，不证明数值正确。** 任何 `request`/`capacity` 数值变化都是语义变更，旧撤离结论一律作废，按 §5 附证据后重新预演。

## 5. 必须另附证据的观测（撤离审批门槛）

快照 `id` 是内容摘要，只能证明"两次内容相同"，不能证明"内容符合集群真相"。以下观测直接进入落位、预算或回暖算术，交付时若与上一版快照不同，必须随快照附齐**证据四件套**，否则不够做撤离审批：

1. 采集时间戳；
2. 来源命令与原始输出（如 `kubectl get … -o json` 的原文）；
3. 集群与上下文标识（kubeconfig context / 集群名）；
4. 采集器版本。

观测清单：

| 观测 | 影响面 | 为什么单看快照不够 |
| --- | --- | --- |
| 任何 `uid`（同名重建） | 对象实例身份 | `compare` 只看到 `replaced`，分不清计划重建与采集错位 |
| `capacity.cpu/memory/slots` | 落位算术 | 数量级错误也能导入（§4） |
| `zone`、`volumes.zones` | 卷兼容硬约束 | 直接改写候选节点集合 |
| `ready` | 预算分子 | 一个 Pod 的就绪变化即可翻转预算阻断 |
| `mode` | 是否可撤离、是否留机 | `pinned` 直接阻断整波；`daemon` 留机占容量 |
| `schedulable`、`taints` | 候选过滤 | 关闭节点在压力下可致 `no_placement` |
| `request.cpu/memory` | 落位算术 | 单位抄错高发区（§4） |
| `node_selector`、`tolerations`、`labels` | 候选过滤 + 预算匹配 | `labels` 同时决定预算选择器命中范围 |
| `desired`、`warmup` | 预算分母、回暖时间线 | 分母抄错直接改预算阈值；回暖改波次可行性 |
| 预算 `selector`、阈值 | 预算判定 | 选择器放宽/收窄改变被保护的 Pod 集合 |
| `owner`、`node` | 归属与现位 | 决定引用完整性与撤离波次范围 |

不需要附证据的情形只有一种：差异仅限于记录顺序、列表顺序或键序（摘要相同，见 §3.1）。

## 6. 样本

### 6.1 正确样本

```json
{
  "name": "beacon-0",
  "namespace": "estuary",
  "uid": "pod-beacon-0-1",
  "node": "gull-ink",
  "owner": "beacon",
  "mode": "managed",
  "ready": true,
  "labels": {"app": "beacon", "tier": "core"},
  "request": {"cpu": 600, "memory": 720},
  "node_selector": {"pool": "shore"},
  "volumes": ["soundings"]
}
```

`cpu: 600` 是 600 毫核（0.6 核），`memory: 720` 是 720 MiB；`uid` 来自本次采集的 `metadata.uid`。

### 6.2 易误交样本

| 写法 | 导入结果 | 说明 |
| --- | --- | --- |
| `"cpu": "600m"` | **400** | 整数字段不接受字符串 |
| `"cpu": 0.6` | **400** | 整数字段不接受浮点；0.6 核应写 600 毫核 |
| `"memory": "720Mi"` | **400** | 单位由契约固定为 MiB，不带后缀 |
| `"memory": 720000` | **200，语义错** | 数量级抄错，落位结论翻转（§4） |
| `"ready": "true"` | **400** | 布尔不接受字符串 |
| 缺少 `uid` | **400** | `uid` 必填 |
| 两个 Pod 相同 `uid` | **400** | `pods 含重复 UID` |
| `managed` 但不写 `owner` | **400** | 托管 Pod 必须声明 owner |
| 预算同时写 `min_available` 和 `max_unavailable` | **400** | 恰好一个 |
| `volumes: ["ghost"]`（引用不存在的卷） | **400** | 引用完整性 |
| `node` 指向未采集的节点 | **400** | 引用完整性 |
| `schema: 2` | **400** | 只受理 Schema 1 |
| 同名对象沿用旧 `uid` | **200，语义错** | 把重建伪装成无变化（§3.2） |
| 同名对象更新 `uid` 但不附证据 | **200，待补证据** | `replaced`，按 §5 补证据 |
| 仅重排记录/列表/键序 | **200，无影响** | 摘要相同（§3.1） |

## 7. 核对命令

准备（从仓库根目录）：

```bash
python3 -m perchcape --port 8768 --state-dir /tmp/perchcape-check &
curl -s http://127.0.0.1:8768/api/perchcape/example -o /tmp/estuary.json
```

### 7-A 验证导入失败（预期 HTTP 400）

```bash
python3 -c "import json; d=json.load(open('/tmp/estuary.json')); d['pods'][0]['request']['cpu']='600m'; json.dump(d, open('/tmp/bad.json','w'))"
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8768/api/perchcape/snapshots \
  -H 'Content-Type: application/json' --data @/tmp/bad.json
# 预期: 400
curl -s -X POST http://127.0.0.1:8768/api/perchcape/snapshots \
  -H 'Content-Type: application/json' --data @/tmp/bad.json
# 预期: {"error": "CPU 请求 必须是 0–1000000000 的整数"}
```

### 7-B 验证摘要等价（预期两次同一 id）

```bash
python3 -c "import json; d=json.load(open('/tmp/estuary.json')); d['nodes'].reverse(); d['pods'].reverse(); json.dump(d, open('/tmp/reordered.json','w'))"
for f in /tmp/estuary.json /tmp/reordered.json; do
  curl -s -X POST http://127.0.0.1:8768/api/perchcape/snapshots \
    -H 'Content-Type: application/json' --data @$f \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])"
done
# 预期: 两行完全相同的 64 位十六进制；
# 内置示例应为 debc029414e17abc617f17903bb8e03941560d58295ec080c0034af2a9b51dc9
```

### 7-C 验证语义变更（预期新 id、replaced、结论翻转）

同名重建：

```bash
python3 -c "import json; d=json.load(open('/tmp/estuary.json')); d['nodes'][0]['uid']='node-gull-ink-2'; json.dump(d, open('/tmp/rebuilt.json','w'))"
OLD=$(curl -s -X POST http://127.0.0.1:8768/api/perchcape/snapshots -H 'Content-Type: application/json' --data @/tmp/estuary.json | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
NEW=$(curl -s -X POST http://127.0.0.1:8768/api/perchcape/snapshots -H 'Content-Type: application/json' --data @/tmp/rebuilt.json | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
test "$OLD" != "$NEW" && echo "新快照: $NEW"
curl -s -X POST http://127.0.0.1:8768/api/perchcape/compare \
  -H 'Content-Type: application/json' -d "{\"left\":\"$OLD\",\"right\":\"$NEW\"}"
# 预期: nodes 集合含 {"key": "gull-ink", "status": "replaced", ...}
```

数量级抄错（导入 200 但结论翻转）：

```bash
python3 -c "import json; d=json.load(open('/tmp/estuary.json')); d['pods'][0]['request']['memory']=720000; json.dump(d, open('/tmp/inflated.json','w'))"
for f in /tmp/estuary.json /tmp/inflated.json; do
  SID=$(curl -s -X POST http://127.0.0.1:8768/api/perchcape/snapshots -H 'Content-Type: application/json' --data @$f | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  curl -s -X POST http://127.0.0.1:8768/api/perchcape/rehearsals -H 'Content-Type: application/json' \
    -d "{\"snapshot\":\"$SID\",\"waves\":[{\"nodes\":[\"gull-ink\"],\"wait\":0}]}" \
    | python3 -c "import sys,json; r=json.load(sys.stdin)['result']; print(r['status'], (r['waves'][0].get('blocker') or {}).get('code'))"
done
# 预期: completed None
#       blocked no_placement
```

内置快捷核对（不起服务、临时目录运行生产接口）：

```bash
python3 -m perchcape --quick snapshot    # 7-A + 7-B：重排等价、未知引用拒绝
python3 -m perchcape --quick compare     # 7-C：同名复建识别
python3 -m perchcape --quick volume      # 卷区硬约束
python3 -m perchcape --quick placement   # 候选随容量变化
python3 -m perchcape --quick all         # 全部 11 项主流程
```

采集器变更后的自查顺序：① 同一集群状态分别用新旧采集器产出并导入，比较 `id`；② `id` 不同则 `compare` 定位差异字段，对照 §2 契约判断是格式问题还是真实变化；③ 差异字段落在 §5 清单内的，收齐证据四件套再交付；④ 跑 `--quick all` 确认服务端基线行为未变。

## 8. 交接表（按对象追到来源）

| Schema 1 字段 | 来源对象 | 来源字段 | 采集命令 | 变更时另附证据 |
| --- | --- | --- | --- | --- |
| `nodes[].name` | Node | `metadata.name` | `kubectl get nodes -o json` | 否（键本身） |
| `nodes[].uid` | Node | `metadata.uid` | 同上 | **是**（重建证据） |
| `nodes[].zone` | Node | `metadata.labels["topology.kubernetes.io/zone"]` | 同上 | **是** |
| `nodes[].capacity.cpu` | Node | `status.allocatable.cpu`，换算毫核 | 同上 | **是** |
| `nodes[].capacity.memory` | Node | `status.allocatable.memory`，换算 MiB | 同上 | **是** |
| `nodes[].capacity.slots` | Node | `status.allocatable.pods` | 同上 | **是** |
| `nodes[].labels` | Node | `metadata.labels`（与选择器相关子集） | 同上 | **是** |
| `nodes[].taints` | Node | `spec.taints[]`（采集端约定字符串编码） | 同上 | **是** |
| `nodes[].schedulable` | Node | `spec.unschedulable` 取反 | 同上 | **是** |
| `workloads[].desired` | Deployment/StatefulSet | `spec.replicas` | `kubectl get deploy,sts -A -o json` | **是** |
| `workloads[].warmup` | 工作负载就绪特征 | 就绪探针/历史回暖推算（约定来源） | 推算依据随快照交付 | **是** |
| `pods[].uid` | Pod | `metadata.uid` | `kubectl get pods -A -o json` | **是**（重建证据） |
| `pods[].node` | Pod | `spec.nodeName` | 同上 | **是** |
| `pods[].owner` | Pod | `metadata.ownerReferences` 顶端控制器名 | 同上 | **是** |
| `pods[].mode` | Pod 控制器类型 | Deployment/StatefulSet→`managed`；DaemonSet→`daemon`；静态/本地→`pinned` | 同上 | **是** |
| `pods[].ready` | Pod | `status.conditions[type=Ready].status` | 同上 | **是** |
| `pods[].request` | Pod | 各容器 `resources.requests` 求和，换算毫核/MiB | 同上 | **是** |
| `pods[].labels` / `node_selector` / `tolerations` | Pod | `metadata.labels`、`spec.nodeSelector`、`spec.tolerations[]` | 同上 | **是** |
| `pods[].volumes` | Pod | `spec.volumes[].name`（限已采集卷） | 同上 | **是** |
| `volumes[].zones` | PV / StorageClass | PV `nodeAffinity`、SC `allowedTopologies` 的区集合 | `kubectl get pv,sc -o json` | **是** |
| `budgets[].selector` | PodDisruptionBudget | `spec.selector.matchLabels` | `kubectl get pdb -A -o json` | **是** |
| `budgets[].min_available` / `max_unavailable` | PodDisruptionBudget | `spec.minAvailable` / `spec.maxUnavailable` | 同上 | **是** |

注意：`taints` 与 `tolerations` 的匹配是字符串集合相减，两者必须使用同一种字符串编码（建议统一 `key` 或 `key:effect`），编码方式本身就是采集契约的一部分，变更编码视同变更内容。

## 9. 反例集：导入成功仍不适合沿用旧撤离结论

以下每条都以 `examples/estuary.json` 为基线单独变更，导入均为 HTTP 200，但旧预演证据（绑定基线 `id` `debc0294…`）不得沿用。方案为波 1 撤离 `gull-ink`、波 2 等待 4 分钟撤离 `gull-sand`。

| # | 变更 | 摘要 | 实测后果 | 正确处置 |
| --- | --- | --- | --- | --- |
| 1 | `beacon-0` 的 `request.memory` 720→720000 | 变 | 候选从 2 个可行节点变为全不可行；波 1 `completed`→`blocked/no_placement` | 重采该 Pod，附单位核对证据，重新预演 |
| 2 | `gull-ink` 的 `uid` 刷新（同名重建） | 变 | `compare` 报 `replaced`；旧证据绑定旧 `id` | 附新 `uid` 的来源输出，重新审批 |
| 3 | `soundings` 卷 `zones` 增加"河西" | 变 | `tern-reed` 变为卷兼容；压力 `reserves: {heron-shale: {cpu: 1900}}` 下 `beacon-0` 落点从 `gull-sand` 变为 `tern-reed` | 重算落位，核对存储拓扑来源 |
| 4 | `beacon-2` 的 `ready` 变为 `false` | 变 | 波 1 预算阻断（`beacon-min`、`core-floor`） | 附就绪状态来源，重新预演 |
| 5 | `beacon` 的 `warmup` 4→40 | 变 | 波 2 预算阻断（替身回暖来不及） | 重算波次间隔 |
| 6 | `gull-sand` 的 `schedulable` 变为 `false` | 变 | 压力 `reserves: {heron-shale: {cpu: 1900}}` 下波 1 `completed`→`blocked/no_placement` | 重算落位 |
| 7 | `beacon` 的 `desired` 3→30 | 变 | `beacon-min` 最小可用 2→20，波 1 预算阻断 | 附副本数来源，重新预演 |
| 8 | 仅重排 `nodes`/`pods` 记录顺序 | **不变** | 无任何影响——唯一可以沿用旧结论的情形 | 无需动作 |

共同教训：HTTP 200 只代表格式合法。凡是摘要变了，旧撤离结论就不再看新输入；凡是 §5 清单内的观测变了，没有证据四件套就不进入撤离审批。
