# Schema 1 → Schema 2 迁移说明

下版快照规约显式表达「卷绑定采集状态」，并把 CPU、内存改为带单位的资源字段。
本文说明两版差异、升级与补采操作、失败恢复，以及如何从新快照追溯老证据并复算。

## 1. 两版字段差异

| 主题 | Schema 1 | Schema 2 |
| --- | --- | --- |
| 版本 | `"schema": 1` | `"schema": 2` |
| 节点 `capacity.cpu/memory`、Pod `request.cpu/memory` | 无单位整数（CPU=毫核、内存=MiB） | 资源量对象 `{"amount": "2.4", "unit": "core"}` |
| Pod 卷状态 | 仅 `volumes` 名称列表，空列表含义不明 | 新增 `volume_binding` 三态 |
| 来源 | 无 | 可选 `provenance` 记录迁移来源、原单位与补录证据 |

资源量单位：

- CPU：`m`（毫核，基准单位）、`core`/`cores`（核，1 core = 1000 m）；
- 内存：`MiB`/`M`（基准单位）、`GiB`/`G`（1 GiB = 1024 MiB）；
- 槽位：`count`（计数，仍为整数）。

`amount` 接受数字字符串或 JSON 整数（不接受浮点），换算到基准单位后必须是
0–1,000,000,000 的整数。因此 `2400 m` 与 `2.4 core` 是等价资源量；对比视图统一
换算到基准单位，不会把等价数值报为差异。

`volume_binding` 三态，含义不可混用：

- `absent`：该 Pod 确实没有卷（采集端确认无绑定）；
- `unknown`：没有取得卷绑定信息，无法证明可挂载，预演前必须补采；
- `bound`：已取得绑定信息，卷名在 `volumes` 中，按落区硬条件校验。

## 2. 读取兼容（新旧读取）

`POST /api/perchcape/snapshots` 同时受理两版，按 `schema` 字段分派：

- Schema 1 解析、规范化、摘要与历史行为完全不变，旧档案继续按原输入复算；
- Schema 2 在受理时即完成单位换算校验与卷绑定一致性校验（如声明了卷就不能是
  `absent`），内部仍以基准单位整数驱动同一套预演引擎。

所有快照按内容摘要（SHA-256）内容寻址。升级产生新摘要，**永不覆盖、不修改**
旧快照；旧计划在档案中只绑定旧摘要，摘要不同即不同对象，不可能静默切到换了
UID 的同名节点。

## 3. 升级操作

```
POST /api/perchcape/snapshots/upgrade
{"snapshot": "<Schema 1 快照摘要>"}
```

升级是确定性的纯数据变换（无时间戳、无随机量），同一份 Schema 1 永远得到同一份
Schema 2，重复调用返回同一摘要。变换规则：

- 无单位整数按原单位包装为资源量（CPU 毫核→`m`，内存 MiB→`MiB`）；
- `volumes` 非空的 Pod 标为 `bound`；空列表因 Schema 1 无法区分「无卷」与「未采」，
  一律保守标为 `unknown`；
- 写入 `provenance`：`origin_snapshot`/`source_snapshot`（老证据摘要）、
  `source_schema=1`、`migration` 版本、`operation="upgrade"`、`units`（原单位）。

返回体的 `collection_required` 列出仍缺卷绑定的 Pod：

- 为空：迁移无歧义，可直接预演；
- 非空：该 Schema 2 快照须补采，预演会被 HTTP 400 拒绝，`inspect` 中相关 Pod 的
  每个候选节点都带 `volume_binding_unknown` 阻断原因。

## 4. 失败恢复：补采

对须补采的 Schema 2 快照，由采集端补录每个 `unknown` Pod 的真实状态：

```
POST /api/perchcape/snapshots/supplement
{
  "snapshot": "<须补采的 Schema 2 快照摘要>",
  "bindings": [
    {"namespace": "kilnfield", "name": "pulse-0", "binding": "absent"},
    {"namespace": "kilnfield", "name": "pulse-1", "binding": "absent"}
  ]
}
```

- `binding` 只能是 `absent`（确认无卷）或 `bound`（已采绑定），且与 `volumes`
  列表一致；引用了卷的 Pod 不能补成 `absent`，反之亦然；
- 只能补录当前处于 `unknown` 的 Pod，重复或越权补录返回 HTTP 400；
- 补采生成又一份新快照（不改写中间快照），`provenance.operation="supplement"`，
  `origin_snapshot` 始终保留最初的 Schema 1 证据摘要，`attested` 列出补录明细。

补采完成后 `collection_required` 为空，即可正常预演；其复算结论与原 Schema 1
档案一致（资源量等价、绑定状态补全后约束不变）。

## 5. 追溯与复算

- `GET /api/perchcape/snapshots/{id}/lineage`：返回 Schema 版本、`origin_snapshot`
  （最初老证据）、`ancestors`（每步操作、来源摘要与原单位）、当前是否仍须补采。
- `GET /api/perchcape/rehearsals/{id}/bundle`：证据包同时含原快照、归档结果与
  lineage，可直接看到来源单位与引用链。
- `GET /api/perchcape/rehearsals/{id}/replay`：按档案绑定的摘要重新取快照并用同一
  规则集复算，`matches` 为真即与历史结果逐字段一致；Schema 1 档案复算时
  `schema=1`，Schema 2 档案 `schema=2`。
- `POST /api/perchcape/compare`：跨版本比较时资源量先换算到基准单位，等价 CPU/内存
  不产生差异；同名节点或 Pod 只要 UID 不同即标记 `replaced`（重建），不会因名称
  相同而被当作同一对象。

## 6. 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all           # 含 migration 工作流，共 12 项
python3 -I scripts/verify_migration.py     # 43 项端到端迁移验收
```

验收夹具位于 `examples/migration/`：

- `clearwater.json`：所有 Pod 都引用卷，升级后无 `unknown`，是可无歧义迁移的快照；
- `kilnfield.json`：含空卷列表的托管与守护 Pod，升级后须补采，用于验证失败恢复。

两份夹具都会先在 Schema 1 下生成历史档案，再验证升级/补采后的复算结论、单位与
引用追溯。
