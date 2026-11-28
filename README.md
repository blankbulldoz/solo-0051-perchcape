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
| POST | `scale-plans` | `{snapshot, steps, boundary?}`，申报并审批低峰缩容边界 |
| GET | `scale-plans` | 缩容审批档案摘要列表 |
| GET | `scale-plans/{id}` | 读取缩容审批与逐步预演 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?, scale_plan?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照、缩容审批与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 低峰缩容审批与撤离试跑

允许降期望副本数的低峰服务可以先申报缩容、审批后再试跑撤离。`scale-plans` 的 `steps` 为有序缩容动作，每项给出 `namespace`、`workload`、成员 `pod` 与 `lag`（期望数改动到真实副本消失的滞后分钟）；`boundary` 可声明 `members` 成员白名单与 `zones` 分区白名单，越界申报直接拒收。审批档案按内容摘要冻结，预演通过 `scale_plan` 引用它。

缩容步骤在第 0 分钟立即下调工作负载期望副本数，百分比预算的分母随之重算；但真实副本在 `lag` 分钟后才消失，消失前仍占用原节点容量并继续贡献就绪数。因此先缩哪一个成员会改变后续波次开始时的目标节点容量。审批预演与每波证据都保留期望数、真实就绪数、分区分布（就绪 / 暖机 / 待退）、待消失与已消失成员。`examples/ebb.json` 是顺序对照案：先缩 `tide/kraken-b`（lag 3）时第一波因 `reef-b` 仍被占满而 `no_placement`，改为先缩 `tide/limpet-b`（lag 0）腾出槽位后整波可走完。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`shrink`、`archive` 或 `web`。正式自动化测试套件留待后续。
