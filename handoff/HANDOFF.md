# 栖岬 · 维护预演交接包

交付对象：接班组值班负责人。
用途：判定哪些案已有足够依据照着排、哪些须重查。
生成日期：2026-11-28。规约版本 `perchcape-1`。

包内分三块：

| 位置 | 是否占附件额度 | 作用 |
| --- | --- | --- |
| `attachments/` | 是（上限 16384 B） | 一份完整快照、两份区/回暖补丁、七份复算结果、一份仅摘要 |
| `index.json` | 否 | 逐件的字节数、sha256、快照/预演标识、处置与差异点 |
| `HANDOFF.md`、`tools/`、`demo/` | 否 | 本说明、复算与复原工具、演示记录 |

额度现状：已用 15886 B，余 498 B。同样七案若各带一份完整 bundle 需 43719 B，
超出额度 2.7 倍；本包靠"共享快照 + 补丁 + 精简结果"压进额度。

---

## 一、按处置排列的交接说明

处置含义：

- **prescribe**：输入与结果都在包内，`verify` 可离线复现同一预演标识，可直接照排（仍须按当时集群核对）。
- **prescribe-with-condition**：可照排，但仅在所列差异成立时；条件写在 `differentiators`，差异由补丁给出。
- **recheck**：包内证据只够说明"这里有坑"，不足照排；须先解决所列差异再重查。
- **unverified**：只有摘要，没有可复算输入；**不得**当作已复算结论。

### 可照排（prescribe）

| 案 | 方案 | 末态就绪数 | 依据 |
| --- | --- | --- | --- |
| `B-two-4` | 撤 `gull-ink`（等 0）→ 撤 `gull-sand`（等 4） | beacon-min 2 / core-floor 5 / sounder-floor 2 | 基准快照，两波完成；第二波前 beacon 替身已回暖 |

### 有条件的照排（prescribe-with-condition）

| 案 | 条件 | 方案 | 末态就绪数 |
| --- | --- | --- | --- |
| `Z-one-ink` | 鹤滩（`heron-shale`）在**河西** | 撤 `gull-ink`（等 0） | 2 / 4 / 1 |
| `W-two-3` | beacon 回暖为 **2 分钟** | 撤 `gull-ink`（等 0）→ 撤 `gull-sand`（等 3） | 2 / 5 / 2 |

`Z-one-ink` 与 `B-one-ink` 的末态就绪数一模一样（2/4/1），只看数看不出差别；
差别在 `beacon-0` 的落点：`B-one-ink` 落 `heron-shale`，`Z-one-ink` 落 `gull-sand`。
条件是区，不是数。`W-two-3` 与 `B-two-3` 同为 3 分钟低谷，结果却相反，差在回暖时长。

### 须重查（recheck）

| 案 | 方案 | 结果 | 为什么不能照排 |
| --- | --- | --- | --- |
| `B-two-3` | 撤 `gull-ink`（等 0）→ 撤 `gull-sand`（等 3） | **blocked**，第二波因 `beacon-min` 阻断 | 低谷 3 分钟短于 beacon 4 分钟回暖；末态就绪数与 `B-two-4` 相同 |
| `B-rev-4` | 撤 `gull-sand`（等 0）→ 撤 `gull-ink`（等 4） | completed，末态 2/4/1 | 同快照、同目标，仅顺序倒置；`beacon-1` 第 4 分钟回暖、`beacon-0` 第 8 分钟，与正序的落位不同 |
| `Z-two-4` | 撤 `gull-ink`（等 0）→ 撤 `gull-sand`（等 4） | **blocked**，第二波因 `beacon-min` 阻断 | 方案与 `B-two-4` 相同；鹤滩改判河西后 `beacon-0` 被挤到 `gull-sand` |

### 未复算（unverified）

| 案 | 形态 | 为何不能采信 |
| --- | --- | --- |
| `L-sand-1` | 上一班次摘要（旧班组快照 `r2`） | 原快照未随包交付，规范波次输入未留存；包内只有末态计数，无逐波预算与搬移明细 |

`L-sand-1` 的 `evidence_grade` 是 `summary-only`，`offline_replay` 为 `false`。
按索引中 `upstream.legacy_snapshot` 与 `upstream.legacy_rehearsal` 到来源档案另取原件后，
`tools/restore_demo.py --upstream ...` 可把结论升级为已复算；升级依据在来源档案，不在这份附件。

---

## 二、两对需要特别区分的案

1. **同输入不同安排**：`B-two-4` 与 `B-rev-4` 用同一份基准快照、同一组两波目标，只把顺序倒过来。
   末态就绪数均为 2/4/1，但完成时刻与回暖时刻不同（正序 `beacon-0` 第 4 分钟、倒序第 8 分钟）。
   所以"同样两波都完成了"不能互换方案。
2. **末态就绪数相同但区/低谷不同**：`B-two-3` 与 `B-two-4` 末态均为 2/5/2，但一个阻断一个完成；
   `Z-one-ink` 与 `B-one-ink` 末态均为 2/4/1，落点不同。两处差异都由包内补丁或 `wait` 字段追到原出处：
   - 区：`attachments/patches/zone-heron-shale-west.json`（`heron-shale.zone` 河东→河西）
   - 低谷：各案 `plan.waves[].wait`（3 与 4）
   - 回暖：`attachments/patches/warmup-beacon-2.json`（`estuary/beacon.warmup` 4→2）

三个反例都在包内，且都能离线重放。**被额度牺牲的是"每案各带整份快照"，
不是"反例本身"**：反例靠共享输入 + 补丁保留下来，差异仍可追溯到唯一一份原快照。

---

## 三、如何判断离线重放与另取证据

逐案看 `index.json.cases[]` 的两个字段：

- `evidence_grade: recomputed-offline` + `offline_replay: true`
  → 只需 `attachments/`：完整快照（或"快照+补丁"）与方案齐全，可按 `tools/verify_package.py` 离线重放，
  复算出的预演标识与 `result_sha256` 应等于索引记录值。这七案都可离线重放。
- `evidence_grade: summary-only` + `offline_replay: false`
  → 不可离线重放；按 `index.json.upstream` 里的 `legacy_snapshot` / `legacy_rehearsal` 另取原件后再说。
  文件里的 `result_sha256` 只是**存档结果的摘要值**，用于取回原件后核对；在取回原件之前它不是可复算证据。

---

## 四、还原演示（一次，可重跑）

```bash
python3 handoff/tools/build_package.py                  # 重建附件（确定性；同输入同标识）
python3 handoff/tools/verify_package.py                 # 逐件校验字节/摘要/补丁/复算/额度
python3 handoff/tools/make_upstream.py --out handoff/upstream-state   # 造出"来源档案"
python3 handoff/tools/restore_demo.py --upstream handoff/upstream-state
```

`restore_demo.py` 打印两段：

- **A 段**：只用 `attachments/`，把共享快照冻结为 `debc0294…`，用两份补丁各复原一个变体快照
  （`bebdafea…`、`5dcd8022…`），逐案重放出与索引一致的预演标识与结果摘要值；并列出
  "最终就绪数"无法区分、但 `status` / `itinerary` / 落点能区分的三对案。
- **B 段**：先展示 `L-sand-1` 在包内缺什么（原快照文件、原方案复算输入），拒绝把它当已复算；
  再按索引到 `upstream-state` 取回 `ac19cdc7…` 快照与 `b67bf127…` 预演，复算并与包内摘要比对，
  一致后才把该案标记为已复算。

演示记录落在 `demo/restore-transcript.json`（不占附件额度）。

---

## 五、给接班组的使用顺序

1. 先跑 `verify_package.py`，确认附件字节与摘要未被改动、七案都能复算、额度未超。
2. 照排只用 `prescribe` 与条件成立的 `prescribe-with-condition`；被列出的差异在真实集群先核对。
3. `recheck` 三案先补齐差异（区、低谷、顺序）再重跑，不要沿用本包结论。
4. `L-sand-1` 按索引另取原件、复算通过后才可用；否则只当线索。

本包是离线预演证据，不读 kubeconfig、不连集群、不执行驱逐；真实维护决策仍须在集群上重新核对。
