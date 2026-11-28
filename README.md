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
| POST | `reconciliations` | 为预演档案补交维护后采样，建立对账案例 |
| POST | `reconciliations/append` | 沿版本链补交采样，先前交接版本保留不改 |
| GET | `reconciliations` | 对账案例与版本索引 |
| GET | `reconciliations/{id}` | 读取某一版对账结论 |
| GET | `reconciliations/{id}/bundle` | 下载对账证据、预演档案与全部采样快照 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 维护后对账

预演证据冻结的是计划，对账回答的是"哪些结论有足够证据确认"。请求体以 `rehearsal` 引用已批准档案，`observations` 给出维护后陆续收集的实际采样：每条采样引用一份已冻结快照（`POST snapshots`），并以 `minute`（维护起点为 0 的相对分钟）或带时区的 `timestamp` 配合 `anchor` 定位时间。

```json
{"rehearsal": "<64 位预演摘要>", "anchor": "2026-11-20T02:00:00+00:00",
 "observations": [{"snapshot": "<64 位快照摘要>", "timestamp": "2026-11-20T02:09:00+00:00", "note": "交班后普查"}]}
```

结论分四档，每条都回指所用观测的快照摘要，值班人可沿 `timeline` 与 `gaps` 回到具体采样：

- **已证实一致（confirmed）**：同一 Pod UID 在源节点与目标节点都被采样看到（冻结的预演输入作为第 0 分钟基线），或风险窗口内有采样且各采样点预算满足保底；
- **实际偏离（deviations）**：同名对象 UID 变化（滚动替换）、实例出现在计划外节点、就绪晚于/早于预演、采样点预算被踩穿等；
- **可能发生（possible）**：两个采样之间没有中间过程，只看到同名 Pod 落在目标节点，无法证明它就是预演中的那个实例；
- **缺证据（missing_evidence）**：风险窗口没有任何采样，或存在观测空档——替身最终就绪不能证明维护中间从未踩预算。

补交采样调用 `reconciliations/append` 并引用 `predecessor`，生成同一 `case` 的下一版本；同一分钟不能用不同快照覆盖既有交接所见，相同输入重复提交返回同一档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`reconcile` 或 `web`。正式自动化测试套件留待后续。
