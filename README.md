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
| POST | `proposals` | 多团队提交替代维护候选，返回候选标识与单独预演证据 |
| GET | `proposals` | 候选登记列表（含状态、合并冲突与可确认标记） |
| GET | `proposals/{id}` | 读取单个候选档案 |
| POST | `proposals/preview` | 单独预演与并入共享时刻表的合并预演对比 |
| POST | `proposals/confirm` | 确认候选进入共享时刻表，冲突时返回 409 及可读理由 |
| POST | `proposals/reject` | 驳回待决候选 |
| POST | `proposals/revoke` | 撤销已确认安排并触发待决候选重新评估 |
| GET | `schedule` | 当前已确认安排合并出的共享维护时刻表 |

候选档案提交后保持原样：同一团队再次提交只会把旧待决候选标记为 `superseded` 留作证据，已确认（`confirmed`）安排不会被新候选悄悄替换。确认时把候选与现有已确认安排拼成一条共享波次序列，复用逐波预演引擎核对维护目标重叠与合并容量。两份候选各自可执行、合起来却阻断第二份计划时，确认请求以 HTTP `409` 返回 `maintenance_overlap` 或 `merged_rehearsal_blocked` 冲突明细。撤销已确认安排后，所有待决候选立即按新时刻表重新评估。审批写入由登记处串行化，两个同时确认同一节点的请求恰好一成一拒，落选方的冲突与其合并预演一致。互不影响的波次可以并行共存于同一时刻表。

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `approvals`。其中 `approvals` 覆盖多团队候选提交、同团队重提保留证据、可读审批冲突、撤销后重评，以及两个同时确认请求的一成一拒与合并预演一致性。正式自动化测试套件留待后续。
