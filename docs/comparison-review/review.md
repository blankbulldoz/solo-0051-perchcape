# 栖岬比较协议 · 设计评审稿

- 状态：评审稿（Draft for review），2026-11-28
- 评审对象：现行差异接口 `/api/perchcape/compare`、预演档案 `/api/perchcape/rehearsals/{id}` 与 `replay`，以及随档案冻结的 `RULESET` 版本
- 结论先行：**现行「差异接口」和「复算接口」都不能独立支撑这两类读者。** 差异接口只比快照内容，复算接口只回一个布尔值与一份完整结果；两者都不记录「这次结果依赖了什么规则」「替身去了哪个区」「低谷有多长」。下面给出可执行的比较协议后，这两件事可以被分开回答，代价与不可判定条件也能写清楚。

本稿所有数字都由 `docs/comparison-review/` 下的脚本对本仓库冻结样例 `examples/estuary.json` 计算得出，可按 §9 逐条重跑。用 `python3 -I` 运行，避免从脚本目录加载同名模块。

---

## 0. 三句话结论

1. **同结果 ≠ 同证据。** 两对具体证据显示：重建同名节点可以逐字节得到同一份结果（A 对），而节点容量对调可以保住所有签名行却把替身送进另一个区（B 对）。前者只是文档不同；后者在「签字」层面必须判为不同。
2. **同端点 ≠ 同经过。** 回暖时长从 2 改 3 后，批准方案上的每一行预算与最终读数都不变，只有低谷长度从 2 分钟变成 3 分钟（C 对）。这类差异对签字无影响，对「能否复演当时经过」是决定性的。
3. **同名/同字段会根据规则版本改变含义。** `min_available: "66%"` 与 `min_available: 2` 在 `desired = 3` 时恰好都取 2，在 `desired = 4` 时取 3 与 2（G 对；阈值表分歧见 S1）；而同一份 `perchcape-1` 标签下，取整规则从 ceiling 变成 floor 会得到相反裁决（R 对）。**所以「两结果等价」这句话必须带规则版本与可比性标准，否则无法判定。**

---

## 1. 评审范围与本稿不做什么

本稿是设计评审，不是实现交付。仓库基线 `0e9e35e` 的代码未改动；新增内容只有本目录的评审稿、可执行原型与证据夹具。所有「建议」都以「若采纳，改哪个模块、付出什么代价」的形式给出，不承诺已实现。

---

## 2. 现行接口实际能回答什么

| 读者问题 | 现行入口 | 实际返回 | 判断 |
| --- | --- | --- | --- |
| 两次结果是否等价 | `POST compare` `{left,right}` | 五类集合的对象级增删/`changed`/`replaced`（`difference.py:4-22`） | **只比快照，不比结果**；也不接受预演 id |
| 预演结果是否可复现 | `GET rehearsals/{id}/replay` | `matches: bool` 与重算结果（`archive.py:41-48`） | 布尔值；差异处不定位 |
| 这次结果依据什么规则 | 档案 `inputs.ruleset` | 仅字符串 `perchcape-1`（`archive.py:25`） | 无规则清单；同标签可对应不同行为 |
| 当时替身去了哪个区 | `bundle` 的 `result.waves[].moves` | 节点名，不含区；区要回到快照查 | 可复原，但需读者自己拼 |
| 低谷有多长 | 无 | 只有逐波的 `budgets` 与 `recovered` | 需重算整条时间线 |

三点结构性限制：

- `compare` 的入参必须是**冻结快照摘要**（`api.py:21-22` → `inspection.py:32-33` → `Archive.input`，`archive.py:15-19`）。把预演 id 传进去直接 `MissingError`（HTTP 404，T2 证据）。
- `difference.compare` 只报对象级字段变化，不知道「这个字段是否影响那次预演」。E 对（只改 label）得到空 diff 但摘要变了；F 对（闲置节点加 500 毫核）得到非空 diff 但结果逐字节相同。
- `replay` 的相等判定是整体 `result == result`（`archive.py:48`）。它把 `end_minute`、`pending`、每波 `recovered` 都算进相等，所以「经过」的差异会被误报成复算失败，而真正的规则差异在标签不变时**完全不可见**（R 对）。

---

## 3. 可比性标准（C0–C4）

把「等价」拆成五个可分别判定的层级。每一层都是上一层的投影；上层相等不蕴含下层相等。

| 层 | 名称 | 相等对象 | 典型用途 | 反例（本仓库实测） |
| --- | --- | --- | --- | --- |
| C0 | 文档 | 归一化快照字节（`Snapshot.id`） | 档案完整性、去重 | E：label 改一字，C0 不等，C2 相等 |
| C1 | 规划内容 | 去掉 `label` 与对象 `uid` 后的五类集合摘要 | 「集群实况是否同一份规划」 | A：UID 重建，C1 相等；F：闲置容量 +500，C1 不等但 C2 相等 |
| C2 | 签字 | 同一方案与压力下，逐波可受理行（`budget/desired/minimum/ready/after/allowed/lost/affected`）+ 终态行 + 拓扑足迹 | **值班签字**：「照这份结果动手是否安全」 | B：C2 签字行全等，拓扑足迹不等 |
| C3 | 经过 | C2 加上逐事件的可达性轨迹与低谷长度 | **审计复演**：「当时到底怎么走过来的」 | C：C2 全等，C3 低谷 2 vs 3 |
| C4 | 依据 | 规则清单摘要 + 每条预算在可达分母上的阈值函数 | 「同名字段是不是同一个意思」 | G：C2 全等，C4 不等（66% 与绝对 2 的阈值表不同） |

三个附属维度必填，否则上层判定无效：

- **方案摘要（scenario）**：`waves` 与 `pressure` 的规范化摘要。不同方案 → 直接 `not-comparable`，即使数值恰好相同（Q1 的 `rail-mist`、T3 的两次 pressure 都是「输入不同、结果相同」）。
- **规则清单（rule manifest）**：可执行的规则内容，而不只是标签。默认清单见 `protocol.py:DEFAULT_RULE`（取整、分母、回暖取值时机、放置排序与偏好、整波目标先关闭、整波失败回滚、阻断后跳过）。
- **探针方案集（probes）**：若声明「在已批方案上等价」，必须同时声明用哪些其它方案验证过。B 对在 P1 上与签字投影全等，在 P2、P3 上不再等价——这叫**潜在差异**（latent）。

判定优先级（`protocol.py:compare_runs`）：

```
not-comparable > undecidable > signoff-differs > latent
  > justification-differs > course-differs > equivalent
```

**「不可判定」是一等结果，不是失败。** 档案只有 `ruleset` 标签时（今天的档案就是这样），协议返回 `undecidable` 并列出所需证据，而不是猜「标签相同所以规则相同」。

---

## 4. 两对具体证据

夹具都由 `build_examples.py` 从冻结样例派生，改动清单见 `examples/manifest.json`。以下摘要均为实测。

| 夹具 | 快照摘要（前 12 位） | 派生改动 |
| --- | --- | --- |
| `base` | `debc029414e1` | 无（即 `examples/estuary.json`） |
| `A-rebuild` | `4a27f9de7c19` | `gull-ink` / `beacon-0` 的 UID 换成新实例 |
| `B-zone` | `8d444514486a` | `heron-shale` 与 `tern-reed` 内存容量对调 |
| `C-warmup` | `2d6057fb0f60` | `sounder.warmup` 2 → 3 |
| `D-rule` | `87b0e11a6772` | `beacon-min` 66% → 67% |
| `E-relabel` | `c81e6e6fabee` | 只改 `label` |
| `F-inert` | `d0e72ff01331` | `tern-flint` CPU +500（未被任何方案用到） |
| `G-absolute` | `90f633439f8f` | `beacon-min` 66% → 绝对 2 |
| `H-orphan` | `fbd69058c385` | 删除两个 sounder Pod，保留工作负载 |

### 4.1 证据对一 · 同名节点重建 vs 替身跨区

**A 对：只改实例身份。** `A-rebuild` = 基础样例 + `gull-ink` 节点 UID 改为 `node-gull-ink-2`、`beacon-0` Pod UID 改为 `pod-beacon-0-2`（`A1`）。

```json
{"nodes": [{"key":"gull-ink","status":"replaced","fields":{"uid":["node-gull-ink-1","node-gull-ink-2"]}}],
 "pods":  [{"key":"estuary/beacon-0","status":"replaced","fields":{"uid":["pod-beacon-0-1","pod-beacon-0-2"]}}]}
```

- 差异接口正确识别为 `replaced`（同名不同实例），不是 `changed`——这点符合规格。
- 但 `simulate(base) == simulate(A-rebuild)` 在 P1/P2/P3 三个方案上**逐字节成立**（`A2`）；结果文本里不含任何 UID（`A3`）。
- 含义：**同一份结果可以由不同的对象实例产生。** 签字可以复用；但档案若只靠 `result` 相等来判断「历史复演成功」，它复演的是数值，不是身份。重建事件必须另存为 lineage（`protocol.lineage`），否则交接时无法回答「这波迁的是重建前还是重建后的 gull-ink」。

**B 对：只对调两个节点的内存容量。** `B-zone` = `heron-shale` 内存 3584→4608、`tern-reed` 4608→3584（`B1`）。差异接口显示两条 `changed/capacity`，没有 Pod、卷或预算变化。

在批准的 P1 方案上：

- 逐波预算行、终态行、`pending`、`end_minute` **全部相同**（`B2`）；
- 唯一区别是 `sounder-0` 从 `河东→河东`（heron-shale）改到 `河东→河西`（tern-reed）（`B3`）。

在 P2 方案上（第二波撤离 `tern-reed`）：

- 基础样例 `completed`；`B-zone` 在第二波被 `budget` 阻断，阻断预算 `core-floor`、`sounder-floor`（`B4`）；
- 被阻断的 `B-zone` 终态反而比完成的基线「更健康」：`core-floor` ready 6 对 5、`sounder-floor` ready 2 对 1（`B5`）。

这就是本稿最重要的判定：

| 层 | A 对 | B 对 |
| --- | --- | --- |
| C2 签字（区策略 `ignore`） | 等价 | 等价（仅在 P1） |
| C2 签字（区策略 `zones`/`require`） | 等价 | **不同** |
| C2 + 探针 P2/P3 | 等价 | **潜在不同**（`latent`） |
| C3 经过 | 等价 | 轨迹相同（`course: true`），但拓扑不同 |
| C4 依据 | 等价 | 等价（规则没变，只是数据变了） |

**结论**：A 对只影响历史审计——签字可复用，但必须把「重建」写进档案的 lineage。B 对影响调度签字——只要签字方关心「替身落在哪个区、哪台机」，P1 上的数值全等并不构成可复用签字；而且它会在 P2 这类相邻方案上翻转裁决，所以「只在 P1 等价」这句话本身必须写进声明。

### 4.2 证据对二 · 回暖低谷 vs 预算字段含义

**C 对：只改 `sounder` 回暖 2→3。** `C-warmup` = `warmup: 2 → 3`（`C1`）。

- P1 上逐波预算、终态、结束分钟全等（`C2`），签字可复用；
- `sounder-0` 就绪分钟从 2 变 3，第二波 `recovered` 也顺延（`C3`）；
- 可达性轨迹在提交瞬间相同，但 `core-floor` 回到 6 的分钟不变、`sounder-floor` 回到 2 的分钟从 2 变 3——**低谷长度 2 分钟对 3 分钟**（`C4`、`C4b`）；
- P3 方案（两波间隔 2 分钟，正好落在低谷里）：基础 `completed`，`C-warmup` 在第二波被阻断（`C5`）。

**G 对：同一字段的两种写法。** `G-absolute` = `beacon-min` 的 `min_available` 由 `"66%"` 改为绝对数 `2`。

| desired | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `66%`（ceiling） | 0 | 1 | 2 | **2** | 3 | 4 | 4 |
| 绝对 `2` | 2 | 2 | 2 | **2** | 2 | 2 | 2 |

在默认快照的 `desired = 3` 上两者恰好都是 2，C2 签字投影全等；但阈值表在 `desired ∈ {0,1,4,5,6}` 上都不同（`S1`），C4 判为 `justification-differs`。**这就是「同名字段承担不同含义」**：报表里都叫 `min_available`/`minimum`，含义是「百分比取整」还是「绝对下限」取决于形态，而未来任何一次副本数变化都会让它们分开。

**R 对：同一 `ruleset` 标签下的取整规则变化。** 在 `D-rule`（`beacon-min = 67%`）上，ceiling 给 `minimum = 3`，floor 给 2：

- 67% 在 shipped ceiling 下 `blocked`（`D1`），在 floor 下 `completed`；
- 两次档案的 `inputs` **指纹完全相等**、`ruleset` 都写 `perchcape-1`，但档案 id 不同、结果相反（`R1`）；
- `replay`：floor 档案在 floor 代码下 `matches: true`，切回 ceiling 代码后 `matches: false`；只有把标签改成 `perchcape-2` 才抛 409（`R2`）。

**结论**：C 对的影响分层——C2 签字无影响（在 P1），C3 审计必须记录低谷长度，且相邻方案（P3）会被它翻转。G 对在 C2 上可等价、C4 上不可等价：签字可复用，但「为什么这个数字是 2」在两种写法下不是同一个理由，审计不能混为一谈。R 对是**规则版本**问题：今天的档案只有一个标签，标签不变就无法判定规则变没变——必须判 `undecidable` 或补规则清单，不能默认等价。

---

## 5. 不同读者可采用的可比性标准

| 读者 | 批准声明应写成 | 必查维度 | 允许忽略 | 判断代价 |
| --- | --- | --- | --- | --- |
| 调度签字人 | 「在方案 P、压力 S、区策略 `zones` 下，C2 等价」 | scenario、C2 可受理 + 终态 + 区足迹、C4 规则清单 | label、UID、低谷长度、非区拓扑细节 | C2 比一次 ≈ 0.6 ms；带 2 个探针 ≈ 1.8 ms（§6.1） |
| 交接审计人 | 「C3 等价，低谷长度逐段相同；重建事件见 lineage」 | scenario、C3 全轨迹、lineage、C4 规则清单 | 其它方案的裁决 | C3 ≈ 1.5 ms / 次 |
| 规则维护人 | 「C4 等价：清单摘要相同，且可达分母上的阈值表逐点相同」 | C4 清单 + 阈值正规形、C0 文档 | 单次结果的数值 | 阈值正规形 ≈ 0.01 ms；C4 ≈ 1.5 ms |
| 只关心「是否同一输入」的人 | 「C0 相同」 | `Snapshot.id` | 其余全部 | 摘要 ≈ 0.06 ms |

三条使用规则：

1. **声明必须带层级、方案、区策略与探针集**，否则不可复核。`equivalent` 不带限定词时应视为「在本次声明的范围内」。
2. **区策略三档**（`ignore` / `zones` / `require`）由签字方事前定，不由比较器临时决定；B 对在 `ignore` 下等价、在另两档下不等——同一对数据可以有两种正确裁决，取决于批准口径。
3. **不可判定必须显式**。档案没有规则清单时，协议返回 `undecidable` 并给出所需证据；如果调用方选择 `allow_unknown_rule=True`，结论里必须标 `assumed: true`，且不得进入签字。

---

## 6. 判断代价与不可判定时所需证据

### 6.1 计算代价（实测，Python 3.11，本机单核近似）

| 操作 | 耗时 | 说明 |
| --- | --- | --- |
| `Snapshot.id`（SHA-256 规范化） | 0.059 ms | 已有 |
| `difference.compare`（6 节点 / 8 Pod） | 0.135 ms | 已有 |
| 规划摘要 C1 | 0.063 ms | 新增，去 label/UID 后哈希 |
| 单次 `simulate`（P1） | 0.313 ms | 已有 |
| 课程轨迹（P1，8 行） | 0.449 ms | 新增，按事件采样而非逐分钟 |
| 低谷抽取 | 0.465 ms | 新增，O(轨迹行) |
| 阈值正规形（全快照预算 × 可达分母） | 0.007 ms | 新增 |
| C1 比较 | 0.510 ms | |
| C2 比较 | 0.559 ms | |
| C2 + 忽略拓扑 + 2 探针 | 1.802 ms | 每多一个探针 ≈ +0.6 ms |
| C3 比较 | 1.518 ms | 两条轨迹各算一次 |
| C4 比较 | 1.515 ms | |
| `archive.replay`（现行） | 0.589 ms | 已有 |
| 现状 288 Pod 快照的单次 `simulate` | 6.6 ms | 采样轨迹约 1.4× simulate |

存储代价（本样例）：

| 工件 | 大小 |
| --- | --- |
| 快照 | 3.8 KB |
| 现行 `result` | 2.4 KB |
| C2 签字投影 | 1.9 KB |
| C3 轨迹（8 行） | 2.0 KB |
| 低谷段（5 条） | 0.6 KB |
| 阈值正规形 | 0.4 KB |
| 规则清单 | 0.3 KB |

**关键取舍**：轨迹按「状态可能改变的分钟」采样（提交点、`ready_at` 跨越点、等待窗口内回暖点），不是逐分钟。`verify_trace.py` 用 120 个固定种子方案把投影与生产 `simulate` 对齐，端点 0 处不一致、回暖分钟 0 处缺失。按分钟全采样在 10080 分钟等待方案上会到万行级，事件采样仍是 8 行。

### 6.2 不可判定时所需证据

| 问题 | 现行档案有没有 | 所需证据 | 补法 |
| --- | --- | --- | --- |
| 规则是否同一版 | 只有标签 `perchcape-1` | 规则清单（字段、取整、分母、回暖取值、排序偏好、回滚） | `record` 存清单摘要，`replay` 比对清单而非标签（§7.4） |
| 同名预算字段含义 | 有原始字段 | 阈值正规形：`mode`、`bound`、`rounding`、可达分母上的取值 | 比较时现算即可，成本 0.007 ms |
| 同日重建是否影响调度 | 有 `replaced` | lineage 记录 + 明确「UID 不进结果」的声明 | `difference` 已给；只需写进档案/报告 |
| 区足迹 | 结果里只有节点名 | 快照的 `zone` 或结果直接带 `to_zone` | 比较时连接即可；建议结果直接存区 |
| 低谷长度 | 无 | 轨迹 + 低谷段（提交分钟、before/after、回到 before 的分钟） | 记录/比较时现算 |
| 等价是否只限该方案 | 无 | 探针方案集与逐探针裁决 | 比较记录里存探针清单 |
| 历史档案当时用的规则 | 只有标签 | 规则清单摘要 + 阈值正规形 + 事后归档时点 | 迁移旧档案：能补清单的标 `reconstructed`，补不了的保留 `undecidable` |

**不可判定的典型形态**（K 对与 R 对已实测）：

- **标签相同、行为不同**：两份 `inputs` 指纹相同，档案 id 不同，结果相反；此时「同输入同结果仅一份档案」的承诺（`PROJECT_SPEC.md` 工作流第 7 条）被打破——不是存储错误，是规则没有进入输入摘要。
- **标签不同、行为相同**：若某次改动只是重命名标签，`replay` 会 409 拒绝，但两次结果可能完全一致。这也是「标签不是证据」的另一面。

---

## 7. 建议的接口形状（设计，不是已实现）

### 7.1 比较入口

建议保留 `POST compare` 的向后兼容语义（C0/对象差异），新增一个独立入口而不是改变旧返回：

```json
POST /api/perchcape/compare
{"left": "<snapshot id>", "right": "<snapshot id>", "level": "C2-signoff",
 "topology": "zones", "probes": [P2, P3], "rule": "<manifest digest>"}
```

或者比较两个预演记录：

```json
POST /api/perchcape/rehearsals/compare
{"left": "<rehearsal id>", "right": "<rehearsal id>", "level": "C3-course"}
```

第二条正是现在缺的：现行 `compare` 只能比快照（T2），要比较两份预演必须自己取 `bundle` 再手工比。原型里 `Run.from_record` 展示了如何以档案为输入，并在规则未知时返回 `undecidable`。

### 7.2 返回形状

```json
{"level":"C2-signoff","verdict":"signoff-differs",
 "dimensions":{"document":{"equal":false},"planning":{"equal":false},
               "scenario":{"equal":true},
               "signoff":{"admissibility":true,"topology":false},
               "basis":{"known":true,"rule_equal":true,"budgets_equal":true},
               "probes":[{"plan":P2,"admissibility_equal":false}]},
 "evidence_needed":["替身节点或保留集合不同，签字需要拓扑策略批准"]}
```

要点：每个维度都给 `equal`，而不是只给总布尔；`evidence_needed` 是给读者的下一步，不是错误信息。

### 7.3 规则清单

把 `RULESET` 从字符串升级为清单（摘要参与 `inputs`）。原型字段见 `protocol.py:DEFAULT_RULE`。旧档案没有清单时：

- 比较返回 `undecidable`（默认）；
- 若调用方坚持比较，`assumed: true` 必须出现在结论里；
- 迁移脚本只能从当时的代码版本重建清单，重建不出的保持不可判定。

### 7.4 代码改动点（若采纳）

| 位置 | 现状 | 建议 | 兼容性 |
| --- | --- | --- | --- |
| `perchcape/__init__.py:3` | `RULESET = 'perchcape-1'` | `RULE_MANIFEST` 字典 + 摘要 | 旧标签保留为 `manifest['id']` |
| `perchcape/availability.py:5-17` | 全局 `threshold`；分母由被选 Pod 的 owner 求 `desired` | 阈值由清单注入；`desired` 语义写入清单 | 默认行为不变 |
| `perchcape/archive.py:25` | `inputs` 只存标签 | 存清单与摘要；保留标签供展示 | 旧档案可读，新档案更严 |
| `perchcape/archive.py:41-48` | `matches: bool` | 增加 `reasons`（按 C2/C3/C4 维度） | 保留 `matches` |
| `perchcape/difference.py:17` | `replaced` 只在有 `uid` 的集合出现 | 文档化：卷/预算/工作负载无 UID，不会出现 `replaced` | 纯文档 |
| `perchcape/api.py:21-22` | `compare` 只收快照 id | 新增记录比较路由 | 旧路由不变 |
| 结果 `moves` | 只有 `from_node/to_node` | 加 `from_zone/to_zone` | 只增字段 |

### 7.5 不做的事

- **不改** `replay` 的整体相等语义；它是「原档案能否重放」的强校验，与「两读者是否可比」是两个问题。比较协议应调用它或并列它，而不是替代它。
- **不把** 探针集写死成默认；探针代表批准口径，必须由签字方提供。
- **不把** `undecidable` 降级成 warning；它在签字里等价于拒绝。

---

## 8. 需要评审拍板的问题

1. **区策略默认取哪档？** 建议签字默认 `zones`（区足迹必须相同），`require` 作为更严的可选档。理由：B 对说明同区换机也可能改变邻波裁决，但区是容量/故障域的最小单位；只比节点名会把「同区换机」判成不同，噪声太大。
2. **C2 是否包含 `lost`/`affected` 名单？** 本稿包含。它让「哪些副本被主动中断」可核对；若签字方只关心计数，可用 `minimal` 投影（`protocol.py` 里去掉这两字段），代价是失去 B5 那类「阻断但端点更健康」的解释力。
3. **探针集最小要求？** 建议签字至少带一个「相邻方案」（如 P2 或 P3），否则 B 对的潜在差异不会被发现。
4. **旧档案怎么标注？** 建议新增 `evidence.basis: "manifest" | "label-only" | "reconstructed"`；只有 `manifest` 可参与 C4 等价。
5. **规则清单由谁签？** 清单摘要应随发布冻结，而不是随代码隐式变化；否则 R 对的同类问题会在下一次取整改动时重演。
6. **低谷长度是否进签字阈值？** 建议不进签字（C2 不阻断），但进审计必填（C3），并要求「低谷内不得安排下一波」作为可选的方案校验（P3 已证明它能翻转裁决）。

---

## 9. 如何核对本稿论点

所有脚本只读冻结样例与派生夹具，不写状态目录。

```bash
# 0) 重新生成派生夹具（幂等；只改 examples/ 下的派生文件）
python3 -I docs/comparison-review/build_examples.py

# 1) 29 条证据论点，逐条打印 PASS/FAIL 与实测值
python3 -I docs/comparison-review/check_claims.py

# 2) 协议原型的裁决表（A–H 对、规则对、方案/压力不匹配、历史档案不可判定）
python3 -I docs/comparison-review/check_protocol.py

# 3) 轨迹投影的精确性抽样（120 个固定种子方案）
python3 -I docs/comparison-review/verify_trace.py

# 4) 基线仍可通过（不改代码）
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

论点与检查编号对照：

| 本稿论点 | 检查 | 说明 |
| --- | --- | --- |
| A 对只影响审计（重建不进结果） | A1–A3 | `replaced` 识别、结果逐字节相同、结果无 UID |
| B 对影响签字（区足迹） | B1–B3 | 差异只在容量；C2 全等但区不同 |
| B 对在相邻方案翻转裁决 | B4–B5 | P2 阻断；被阻断者端点更健康 |
| C 对 C2 无影响、C3 有影响 | C1–C4b | 低谷长度 2 vs 3 |
| C 对可翻转相邻方案 | C5 | P3 阻断 |
| 同名字段不同含义（百分比 vs 绝对） | S1 | 阈值表在 desired 0/1/4/5/6 分歧，3 处相同 |
| 同名字段不同含义（desired 由实况推导） | U1–U2 | 删光 Pod 后 `desired=0`、`allowed=true` |
| 规则版本不可见 | R1–R3 | 同 `inputs` 指纹、同标签、相反结果 |
| 不同方案/压力不可比 | check_protocol 的 `not-comparable` 行；T3 | 输入不同、结果相同 |
| 差异接口不能比预演 | T1–T2 | 预演 id → 404 |
| 现行 replay 无法定位差异 | R2 | 仅布尔值；标签变化才 409 |

---

## 10. 局限与未验证部分

- 原型 `protocol.py` 通过替换 `availability.threshold` 来执行 floor 规则，这是**评审用旁路**，不是建议的生产实现；生产应把清单注入 `check`。
- C1「去掉 UID」是按本仓库语义的近似：如果将来 UID 参与放置（例如按实例做亲和），C1 必须重新定义并降级为「不可直接推断 C2」。
- 探针集只验证可受理维度，不验证拓扑；若批准口径包含区，探针也应比区足迹。
- 轨迹采样以 `Replica.ready(minute)` 的分段常数为前提（`state.py:14`）。若将来引入连续衰减或按分钟扣减，事件的有限集合不再成立，需改为逐分钟或预计算断点。
- 288 Pod 的规模数据来自合成扩展（§6.1 最后一行），不是生产采集。
- 本稿没有处理跨命名空间预算重叠之外的规则（如拓扑分布约束）；它们都应进入规则清单，否则 C4 不可判定。
