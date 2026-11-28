# r051 交接：照回暖表等够后，下一波仍撤不了

## 现象与本地案例

值班时第一波撤离后，按回暖表（beacon 暖机 4 分钟）多等了一会再撤第二波，仍然撤不了。
本目录用栖岬内置示例 `examples/estuary.json` 复现了该现象，并把两次「撤不了」拆成两种不同致因：

| 运行 | 输入差异 | 结果 | 致因 |
| --- | --- | --- | --- |
| `r1-standin-not-ready` | 第二波前只等 3 分钟 | 第二波 blocked / `budget` | **替身未就绪**：beacon-0 替身第 4 分钟才就绪 |
| `r2-incident-no-placement` | 与 r1 仅差 wait 3→4 | 第二波 blocked / `no_placement` | **资源不足**：预算全过，但 heron-shale 缺 cpu 50m |
| `r3-control-volume-zone` | 卷 soundings 允许区误配为「西外」 | 第二波 blocked / `no_placement` | **卷落区**：全部候选被 `volume_zone` 拒绝 |

三次运行的最终状态行完全相同（`blocked`、第二波 `blocked`、已撤离 `[gull-ink]` 或同构），
r2 与 r3 连阻断码都一样。**只比对最终状态会把两次失败混为一次**，必须读每波证据。

## 一键复演

```bash
python3 handover/r051/run_path.py
```

脚本启动临时栖岬服务（临时状态目录，不污染 `.perchcape-state`），冻结 `inputs/` 下三份快照，
按 `inputs/plans.json` 执行 7 次预演，每轮证据落盘到 `evidence/`，并校验 17 项签名。
全部 PASS 且退出码为 0 即复现成功。预演 id 由内容摘要决定，重复运行结果不变。

## 诊断路径（交接人逐步执行）

1. **健康基线** `evidence/baseline.json`：无压力、等够 4 分钟时两波都 `completed`，
   第二波 `moves` 显示 beacon-1 替身落 heron-shale、第 8 分钟就绪。
   作用：证明回暖表本身没写错，并留下健康时的 candidates 参照。
2. **复现第一次阻断** `evidence/r1-standin-not-ready.json`：与 r2 相同的快照和压力，
   只把第二波前等待改成 3 分钟。看三处：
   - 第二波 `blocker.code = budget`，`blocker.budgets = ["estuary/beacon-min"]`；
   - 第二波 `budgets` 里 beacon-min `after=1 < minimum=2`；
   - 顶层 `pending` 列出 `estuary/beacon-0` 第 4 分钟才就绪，而第二波在第 3 分钟试算。
   结论：第一次阻断**确实来自替身未就绪**，与值班记录一致。
3. **照回暖表等够** `evidence/r2-incident-no-placement.json`：与 r1 仅差 wait 3→4。
   第二波 `budgets` 三行全部 `allowed=true`——**预算按回暖表通过了**；
   但 `blocker.code = no_placement`、`blocker.pod = estuary/beacon-1`，仍没有可落位节点。
4. **读 candidates 归因**：r2 第二波 `blocker.candidates` 中，
   唯一 `resources` 行在 heron-shale（`missing: {cpu: 50}`）；
   tern-reed / tern-flint 的 `volume_zone` 行在健康基线里同样存在，是背景噪声。
   对照基线，**唯一变化的行就是 heron-shale 新增的 resources 拒绝** → 归因：资源不足
   （第一波两个替身落位后，河东最后一个开放候选少了 50m）。
5. **最小复演对照** `evidence/r3-control-volume-zone.json`：同一现象形状
   （第一波完成、等够 4 分钟、第二波预算全过、`no_placement`），
   但 candidates 里**没有任何 resources 行**，六个节点全部被 `volume_zone` 拒绝 → 归因：卷落区。
   判读规则：**有 resources 行 → 资源不足；无 resources 行且全员 volume_zone → 卷落区。**
6. **验证归因**（见下节 v1/v2/v3）。
7. **复算归档**：`GET /api/perchcape/rehearsals/{id}/replay` 对 r1/r2/r3 均返回 `matches: true`
   （见 `evidence/*.replay.json`），证据可独立复算。

## 最早改变结论的观测

r2 第二波证据里 **`budgets` 三行全部 `allowed=true`（第 4 分钟）**。
引擎先核算预算再试算落位（`perchcape/wave.py`），所以这行记录在 blocker 之前落盘；
从这一刻起「只是回暖不够，再等一会」即被证伪，结论必须改为「落位失败」。
此前的所有观测（第一波 moves、pending 里 beacon-0 第 4 分钟就绪）在两种致因下完全相同。
r1 与 r2 的证据按求值顺序逐项对比，第一处分叉就是这个 budgets 数组。

## 为什么最终状态对比会误判

- r1 vs r2：同为「第二波 blocked」，但一个是预算、一个是落位；继续等只能解 r1，解不了 r2。
- r2 vs r3：连 `blocker.code` 都是 `no_placement`，只有 candidates 行不同。
- 静态核对同样不足：`evidence/inspect-beacon-1-static.json` 显示 beacon-1 有两个可落位节点
  （gull-ink、heron-shale）——inspect 按快照当前状态试算，不含第一波替身落位后的占用。
  本案例的短缺只在第一波完成后的动态状态里出现，必须以逐波预演证据为准。

## 最小复演对照：卷落区 vs 资源不足

不改工作负载规模（三份输入的副本数、请求、Pod 清单完全一致），最小对照为 r2 ↔ r3：

- r2 = s0 + heron-shale 预留 300m → 资源不足签名（唯一 resources 行，缺 50m）。
- r3 = s1（soundings 允许区 河东→西外，一个字符串字段）→ 卷落区签名（零 resources 行）。

一个结构性事实（交接时可直接引用）：在 `gull-ink → gull-sand` 这个波次计划下，
**第二波不可能出现纯卷落区阻断**。beacon-0 替身与 beacon-1 约束完全相同，
第一波能接住替身的节点必然也能接住 beacon-1——除非余量被耗尽（资源不足）；
若替身只能落到第二波目标 gull-sand 上，则第二波在预算环节就会阻断（两个 beacon 同时被驱逐），
根本走不到落位。因此该计划下「预算通过后的 no_placement」必为资源不足；
r3 为展示纯卷落区签名，第一波改为撤离 tern-reed（不产生 beacon 替身）。

## 能验证归因的下一步操作

| 运行 | 操作 | 预期 | 验证的归因 |
| --- | --- | --- | --- |
| `v1-r2-fix-resources` | heron-shale 预留 300→250（释放 50m） | 第二波 completed | r2 = 资源不足 |
| `v2-r3-fix-zone` | soundings 允许区改回河东（即 s0），同一波次计划 | 第二波 completed | r3 = 卷落区 |
| `v3-r2-alt-widen-zone` | soundings 放宽为 河东+河西，预留保持 300m | 第二波 completed | r2 处在两约束交点：放宽卷区也能解锁，但相对健康基线的唯一变化是 50m 预留，故归因仍为资源不足；v3 只是备选处置 |

对应到真实集群的下一步：r2 情形 → 在 heron-shale 上释放 50m CPU（或等量调小预留）后重试第二波；
若误判为卷落区去改存储区，虽也能绕过（v3），但会扩大变更面。
r3 情形 → 修正卷允许区配置；加资源无效（r3 证据里没有任何 resources 行）。

## 手动等价命令（不依赖脚本）

```bash
python3 -m perchcape --port 8768 --state-dir /tmp/r051-state &
curl -s -X POST localhost:8768/api/perchcape/snapshots -d @handover/r051/inputs/s0-estuary.json
curl -s -X POST localhost:8768/api/perchcape/rehearsals -d '{
  "snapshot": "<上一步返回的 id>",
  "waves": [{"nodes": ["gull-ink"], "wait": 0}, {"nodes": ["gull-sand"], "wait": 4}],
  "pressure": {"reserves": {"heron-shale": {"cpu": 300}}}}'
curl -s localhost:8768/api/perchcape/rehearsals/<预演 id>/replay
```

## 文件清单

- `inputs/s0-estuary.json`：内置示例原样（与 `examples/estuary.json` 内容摘要一致）。
- `inputs/s1-soundings-nowhere.json`：仅 soundings 允许区改为「西外」。
- `inputs/s2-soundings-widened.json`：仅 soundings 允许区放宽为 河东+河西。
- `inputs/plans.json`：七次运行的完整输入与预期签名（即可执行的诊断路径）。
- `run_path.py`：一键复演 + 签名校验。
- `evidence/`：每次运行的完整归档（输入 + 逐波结果）、r1/r2/r3 的 replay 复算、
  r2 的 bundle（原快照 + 证据）、beacon-1 的静态 inspect 对照。
