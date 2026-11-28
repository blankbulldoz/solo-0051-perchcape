# 栖岬整波落位独立校验

这套工件与生产包 `perchcape.placement` / `perchcape.candidates` **完全隔离**：
穷举校验器 `solver.py` 不导入任何生产放置代码，只消费经 `perchcape.snapshot`
规范化后的快照，独立重写全部硬约束（关闭/离线节点、node_selector、污点、卷区、
CPU/内存/槽位），再用带回溯的完整枚举给出确定结论。生产策略通过
`production_adapter.py` 单独调用，二者结果交叉比对。

## 运行

需要 Python 3.11+，无第三方依赖。在仓库根目录：

```bash
python3 -I verification/verify_placement.py
# 自定义模糊实例数量
python3 -I verification/verify_placement.py --fuzz 120
```

`-I` 保证脚本不被当前目录中植入的同名模块干扰。运行结束在
`verification/reports/` 写出带时间戳的 JSON/Markdown 报告，并刷新 `latest.*`。
进程以非零退出码表示出现期望不符、提交状态错误或 HTTP 半波核对失败。

## 三类结论如何区分

| 报告 verdict | 含义 | 维护人应如何理解 |
| --- | --- | --- |
| `input_blocked` / `agree_infeasible` | 独立穷举**完整枚举**后判定 `infeasible`，生产贪心同样失败 | 输入本身必然受阻，换策略也无解 |
| `strategy_miss` | 穷举判定 `feasible` 并给出整波落位，但生产贪心返回 `no_placement` | 当前贪心选择没找到排法，**不是**无解；报告附可行落位 |
| `submit_error` | 失败波留下半波动作、drained 未回滚、后续波未跳过，或穷举无解而生产声称成功 | 提交状态/实现错误，需修代码 |
| `agree_feasible` | 两边都成功，且贪心每个落点经独立约束复核合法 | 正常 |
| `indeterminate` | 模糊搜索触达节点上限（仅在显式 `node_limit` 下出现） | 证据不足，不计入可行/无解 |

## 手写案例（`fixtures/`）

- `A01_resource_infeasible`：每个 Pod 都有两个候选，但 CPU/内存形状让三个 Pod
  无法装入两个落点——输入必然受阻。`A01b` 放宽 gamma 一档资源后翻转为可行，
  证明 CPU/内存请求实际改变答案。
- `A02_volume_zone_infeasible`：两个卷区 Pod 钉在同一区、单槽目标节点接不下。
  `A02b` 扩大卷允许区后翻转，证明卷区硬条件实际改变答案。
- `B01_greedy_miss`：卷区参与下，贪心最紧适配抢占唯一小节点而误判，穷举给出
  可行整波；`B01b` 放开卷区后贪心也成功。
- `B02_greedy_miss_resource`：无卷/选择器/污点，纯 CPU/内存碎片触发贪心遗漏；
  `B02b` 给目标节点加 200m CPU 后贪心成功。
- `C01_feasible_agree`：宽裕可行基线，覆盖污点容忍与卷 Pod，并复核贪心落位合法性。

## 确定性模糊扫描

`fuzzgen.py` 用固定种子生成 3–7 节点、2–8 待迁 Pod 的随机实例，随机化
CPU/内存/槽位形状、卷区、选择器、污点、schedulable 与压力预留。同种子结果
逐位可复现；扫描会独立发现手写之外的贪心遗漏（如 `fuzz-0024`）。

## 半波提交核对

- 每个阻断案例都经生产 `rehearsal.simulate` 核对：失败波 `moves` 为空、
  `drained` 回滚、后续波 `skipped`。
- `http_submission_guard()` 额外启动真实 HTTP 服务，对 `B01` 走
  `POST /api/perchcape/rehearsals`，再 GET 回读落盘档案，确认失败时
  档案内无半波动作且 drained 为空。
