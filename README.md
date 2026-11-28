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
| POST | `rehearsals` | `{snapshot, waves, pressure?, search?}`，逐波试算并保存证据 |
| POST | `rehearsals/probe` | 同请求体，不落盘试算并返回搜索分支数、回退、耗时与提示复用 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |
| GET | `rehearsals/{id}/lineage` | 本请求沿用的历史成功落位及来源档案 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

### 整波重排搜索

逐个快排（贪心）可能在最后一个 Pod 上找不到位置，即使重排前面的某个 Pod 就能救活整波。预演在快排失败后自动运行确定性的深度优先整波搜索：保留与历史一致的放置排序，必要时回退重排前置 Pod，找到完整排法才原子提交整波；任一分支失败都会丢弃候选分支，不留下半波落位。

请求体可选 `search`，例如 `{"deadline_seconds": 2}`（默认 2 秒，允许 0–60；填 `0` 表示只用历史快排、不回溯）。阻断原因分三类，语义不同：

| 阻断码 | 含义 |
| --- | --- |
| `no_placement` | 仅快排模式（时限 0）下，逐个放置策略未找到完整排法，未尝试回溯 |
| `search_exhausted` | 回溯在时限内遍历了全部候选分支，可确定该波无解 |
| `search_timeout` | 回溯达到时限仍未找到完整排法，但尚未穷尽，不能据此断言无解 |

每波档案的 `search` 字段只保存结论性标志（`engine`、`deadline_seconds`、`exhausted`、`timed_out`）。访问分支数、回退次数、墙钟耗时与历史落位复用情况会随运行环境和档案历史变化，不写入证据；需要这些过程指标时调用 `POST rehearsals/probe` 做一次不落盘的试算。相同请求的证据字节因此完全一致、可幂等复算。

### 历史落位沿用与溯源

当同一快照存在多份完整排法时，搜索优先沿用历史上已成功预演中每个 Pod 的落点；只有该落点在当前约束下不可行、或会导致整波失败时才改放。历史提示只影响搜索顺序，不改变档案身份与结果字节。`GET rehearsals/{id}/lineage` 返回本请求复用了哪些历史落位及其来源档案；档案页的“落位溯源”按钮给出同样的说明。

`examples/contest.json` 是卷区受限、高 CPU、高内存三类 Pod 竞争同一批节点的场景：快排把高内存 Pod 占在河东，导致卷 Pod 最后无处可去，回溯把该前置 Pod 改放到河西后整波成功。`examples/batch.json` 在短时限下返回 `search_timeout`，在充足时限下返回 `search_exhausted`，可对照两种结论的差别。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`reschedule`、`archive` 或 `web`。正式自动化测试套件留待后续。
