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
| POST | `runbooks` | `{rehearsal}`，把已通过的预演冻结为逐节点执行单 |
| GET | `runbooks/{id}/sheet` | 下载可离线打勾的执行单 |
| POST | `runbooks/{id}/backfills` | 导入已填执行单，按观察时间合并，返回当前状态 |
| GET | `runbooks/{id}/view` | 当前状态、波次放行、重新核对与下一步动作 |
| GET | `runbooks/{id}/bundle` | 下载执行单、回填与来源链 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 执行单与回填

预演通过后，工作台会显示“逐节点执行单”：下载 JSON、离线按节点打勾、再导入回填。执行单与预演、快照、规约版本一一绑定，生成后不再改写；预演档案本身始终保留当时的预测。

回填只追加，不覆盖。每条 `done` / `failed` 观察带有 `observed_at`（带时区 ISO-8601），合并时只认这个时间，与导入顺序无关：

- 同一份回填重复导入得到同一标识，当前状态不变；两个班组各导回同一份完成记录时各留来源，但不会重复计数或提前放行。
- 较新的观察覆盖较旧的观察；同一时刻出现不同内容标记为冲突。
- 后续班组只证实“创建替身”时，`replacement_ready` 会因缺少前置确认而阻断。
- 实际落点或就绪时间与预演不同时进入“需重新核对”；复核者在较新的观察上设 `review: true` 才放行。
- 只有前一波全部动作被证实且无阻断，下一波才标为可开始；工作台同时列出下一波尚未完成的动作。

`examples/backfills/` 提供四份乱序回填：`shift-c-ready.json`（只证实就绪）、`shift-b-creates.json`（只证实替身已创建）、`shift-a-drains.json`（最先的观察最后导入）、`shift-d-corrects.json`（用新观察把 `beacon-0` 的落点和就绪时间改为 `tern-reed` / 第 5 分钟）。按 C、B、A 顺序导入后，第一波才足以开始第二波；再导入 D 会进入“需重新核对”，直到复核者在较新的观察上确认。四份文件绑定本仓库示例生成的执行单摘要，可直接用于演练。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `runbook`。`runbook` 依次导入三份乱序回填，验证重复导入不提前放行、后续班组补证才推进、新观察纠正节点与时间后才放行。正式自动化测试套件留待后续。
