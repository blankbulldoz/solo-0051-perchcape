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
| GET | `example/{name}` | 按名读取示例（`estuary`、`handoff`） |
| POST | `snapshots` | 上传 Schema 1，获得稳定摘要 `id` |
| GET | `snapshots/{id}` | 读取已冻结快照 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/services` | 同一档案的按服务操作视图 |
| POST | `rehearsals/{id}/retry` | 沿用快照与压力条件、只改波次的重试及分类 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 服务操作视图与重试

结果页在「按波次」之外提供「按服务」视角。服务视图不重新试算，只把同一档案的波次事实按工作负载（服务）重组，因此两个视角引用同一批落位动作、预算行与回暖证据。每个服务卡片给出：

- 首个真实风险：最早出现就绪副本损失且被预算拒绝的波，可一键回到对应波次并查看备选输入；
- 处置判断：依据本服务涉及的预算行，区分「先等回暖恢复」与「仍须更换节点落点」。判断只看本服务自己的预算证据，不沿用同一落点上其他服务的结论；重叠预算（选择器覆盖多个服务）会显式标记；
- 备选落点：对受影响副本在已撤离节点集合之外重新核对候选资格与拒绝原因。

`POST rehearsals/{id}/retry` 沿用原快照与压力条件，只允许调整波次；请求若携带 `pressure` 返回 `400`。响应按输入差异把重试分为三类，便于交接时分清动作：

| `kind` | 含义 | 判定 |
| --- | --- | --- |
| `wait_changed` | 调整等待 | 各波目标节点集合不变，仅 `wait` 改变 |
| `target_changed` | 更换目标 | 任一波的节点集合改变，或波次数改变 |
| `view_only` | 仅换查看顺序 | 波次方案与原档案完全一致 |

`view_only` 不改输入，归档内容摘要不变，因此返回与原档案相同的 `id`；其余两类生成新档案。切换服务视角的排序或仅重新查看，都属于这一类。

`examples/handoff.json` 是并列场景快照：第一波两个服务各损失一个副本，回暖后第二波又被重叠预算拦住；其中一个服务等待回暖即可恢复，另一个服务因同波损失两个副本、稳态仍低于保底，必须更换节点落点。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`handoff` 或 `web`。正式自动化测试套件留待后续。
