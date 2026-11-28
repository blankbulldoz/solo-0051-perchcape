# 栖岬 Perchcape

栖岬以 Kubernetes 节点、Pod、卷及可用性预算快照为输入，预演计划维护中的主动撤离。按波显示目标节点、替身落位、就绪时间、可用性变化和阻断原因。值班人员可以下载证据、复算原始结论及比较输入快照。

## 启动

需要 Python 3.11 或更高版本。服务端和浏览器均无需安装第三方依赖。

```bash
python3 -m perchcape --port 8768
```

打开 `http://127.0.0.1:8768`。页面载入 `examples/estuary.json`，并填写两波示例。运行后第一波迁移 `gull-ink` 的两个托管 Pod，保留 `shore-watch`。第二波等待 4 分钟再撤离 `gull-sand`。改成 3 分钟可看到回暖之前的预算阻断。也可核对 `estuary/beacon-0` 的候选节点，查看待迁卷对落区的限制。

快照及预演证据写入 `.perchcape-state`，可用 `--state-dir` 指定其他目录。服务默认只监听本机。预演不读取 kubeconfig，不连接集群，不执行驱逐。

## 本地输入与接口

输入为栖岬 Schema 1 JSON，样例列出节点、工作负载、Pod、卷和维护预算集合。节点和 Pod 有稳定名称及采样 UID。CPU 用毫核，内存用 MiB，等待和回暖用分钟。Pod 标签决定适用的维护预算，`node_selector`、`tolerations`、`volumes` 分别限制节点标签、污点和卷可达区。`managed`、`daemon`、`pinned` 分别代表托管、有原机常驻职责和不可撤离的 Pod。

以 `/api/perchcape/` 为前缀：

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| GET | `example` | 本地示例 |
| POST | `snapshots` | 上传 Schema 1，获得稳定摘要 `id` |
| GET | `snapshots/{id}` | 读取已冻结快照 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 临时切区应急

当一个区暂时失去节点时，值班人可以在**同一份只读快照**上生成临时切区方案，先保住高优先级服务，再评估回迁。应急试算不修改快照，也不触碰真实集群。

应急策略包含四部分：

- `source_zone`：失去节点的故障区，区内节点在试算中整体置为不可用。
- `zone_latency`：每个候选区相对故障区依赖路径的实测延迟（毫秒）。同一工作负载声明各自的 `latency_budget`，超预算的候选区直接排除；两个服务可以共享一块可迁卷而预算不同。
- `workloads`：按工作负载给出 `priority`（数字越小优先级越高）与跨区延迟预算。切区按优先级逐副本安置，高优先级先占容量。
- `movable_volumes`：声明卷可以临时迁到哪些区，以及卸卷、挂卷耗时。卷的原生落区仍是硬条件，未声明可迁的区一律拒绝。

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| POST | `emergencies` | `{snapshot, policy}`，生成切区、未救回项与回迁计划并归档 |
| GET | `emergencies` | 应急证据摘要列表 |
| GET | `emergencies/{id}` | 读取应急档案 |
| GET | `emergencies/{id}/bundle` | 下载原快照与应急证据 |
| GET | `emergencies/{id}/replay` | 以原快照与策略复算并比较 |

返回结果分两段。`cutover` 按优先级列出救回副本的落点、实测延迟与预算、临时卷迁移，以及未救回项（守护副本、固定副本、或所有候选区都被延迟/卷/容量壁垒挡住的副本）及其逐节点阻断原因。`reflow` 在 `assume_recovered` 为假时只给出“故障区尚未恢复”的评估；为真时按 `reflow_batch` 分批回迁，每批先核对维护预算（剩余服务在替身回暖期间仍须满足保底），击穿则整批不提交。`closure.earliest_minute` 给出可安全结束应急状态的最早分钟，条件未全部满足时为 `null`。

`examples/failover.json` 是双区加远区的应急示例。`python3 -m perchcape --quick failover-far` 演示远区有容量但延迟与卷不可接受、只能降级救急的场景；`--quick failover-reflow` 演示故障区恢复后的分阶段回迁与最早结束条件。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 13 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web`、`failover-far` 或 `failover-reflow`。正式自动化测试套件留待后续。
