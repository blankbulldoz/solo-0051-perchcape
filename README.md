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
| POST | `continuations` | `{snapshot, previous, decisions?}`，在新快照上续跑旧预演未完成的波次 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 中途续跑

维护执行到一半时，集群可能已经换节点或发生容量漂移。`POST continuations` 用一份新快照接管旧档案里没跑完的波次：

```json
{"snapshot":"新快照摘要","previous":"旧预演摘要","decisions":{"2":"retry"}}
```

服务不会相信旧结论，而是逐条核对新快照里真实存在的 Pod、节点和卷：

- 旧记录标记完成、且新快照仍能对上证据的动作记为 `inherited`，直接计入已撤离节点与容量占用，本轮不再重新计划。
- 证据对不上（节点同名重建、托管 Pod 回到原机、Pod 消失或已改挂别处、卷落区不再成立）的波次记为 `rejected`，暂不推进，必须用 `decisions` 显式选择 `retry`（按新快照重做）或 `drop`（放弃该波）。
- 尚未开始的波次按新快照继续，正常受预算、放置和等待约束。

未给出处置时返回 `status: "needs_decision"` 与 `decisions_required`，此时只返回预演视图而不入档。给出完整处置后结果写入档案，`replay` 只凭新旧两份冻结输入即可复算出相同结果。继承与否决的逐项理由在 `result.inheritance` 中，包含 UID、就绪状态、请求量和卷的实测差异（`drift`）。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`switch` 或 `web`。`switch` 使用 `examples/estuary.json` 与 `examples/estuary-resume.json` 演示一次部分继承、部分被否决的续跑。正式自动化测试套件留待后续。
