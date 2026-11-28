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
| POST | `advice` | `{snapshot, waves, pressure?, max_extra_waves?}`，为首个阻断波生成可重试拆波建议 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |
| GET | `rehearsals/{id}/advice` | 查询参数 `max_extra_waves`，按失败档案原输入复算拆波建议 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 阻断旁的拆波建议

预演被预算或落位阻断时，工作台在阻断记录旁给出可直接重试的拆波建议。顾问只重组第一个阻断波：之前已完成的波次原样冻结，其后各波的节点与相对顺序保持不变。阻断波的目标节点可在 `max_extra_waves`（0–8，默认 2）限定的新增波次内拆成多组，组间等待只取零或后续替身的回暖时刻，因此搜索空间有界且确定。每个候选都走与正式预演相同的整波事务引擎，失败即整波撤销，所以建议案在独立预演时仍会通过。

返回的 `options` 是 Pareto 前沿：一个方案若在新增波次和完成时刻上都不优于另一方案就会被剔除，从而在“少拆波”与“早完成”之间暴露真实权衡。每个方案带 `node_order_preserved`、新增等待分钟和完整 `revised_plan`，页面上可分别对建议案与原案发起独立预演。两个诊断字段区分等待的作用：`waiting_can_help` 表示存在回暖解锁预算的时刻；`placement_only` 表示阻断纯属落位容量——此模型中等待不会释放容量，继续等待无济于事。硬阻断（故障目标、固定 Pod）返回 `hard_blocker` 且不搜索；上限内确实无解时 `options` 为空。失败档案的 `replay` 仍绑定原输入，拆波建议通过 `rehearsals/{id}/advice` 从同一份冻结输入复算，不会改写历史证据。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`advice`、`risk`、`archive` 或 `web`。正式自动化测试套件留待后续。
