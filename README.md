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

## 观测片段与时间切片

采集作业会在不同时间分别拿到节点、Pod、卷、工作负载与预算，单个对象的两次采样之间还可能发生同名复建。栖岬受理带时间证据的观测片段，每个片段声明：

- `sampled_at`：采样时刻；
- `effective_from`：可证明的生效起点，可早于采样时刻（例如预算文档晚到、但载明早已生效），缺省取采样时刻；
- `observed_until`：最后一次见到该版本的时刻，缺省表示该方向没有失效证据、时间线开放。

装配时只拼接在同一时刻**同时被证据覆盖**的对象版本，绝不把"最新版本"向过去外推。同名节点或 Pod 的 UID 变化识别为复建：复建两侧分别成切片，没有证据覆盖的间隙只形成候选切片。输出逐切片给出：

- 可证明时间范围（右端开放时明确标注不可向未来外推）；
- 采用的每个对象版本、生效/末次观测时刻与采集来源；
- 缺失证据（覆盖不完整、复建间隙、引用未闭合、开放右端）；
- `reliable`（可据此回到该时点复核并批准维护）或 `candidate`（证据不足、暂不可批准）的定性与可读结论。

可靠切片可冻结为普通 Schema 1 快照并直接驱动预演；候选切片的冻结请求会被拒绝。矛盾时间线（同一对象两个版本的可证明区间重叠，或开放旧实例与新实例并存）在装配时整份拒绝。示例见 `examples/tidewatch-observations.json`。

新增接口（前缀同为 `/api/perchcape/`）：

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| GET | `example-observations` | 观测集合示例 |
| POST | `observations` | 冻结观测片段集合，获得稳定摘要 `id` |
| GET | `observations/{id}` | 读取已冻结观测集合 |
| POST | `time-slices` | `{observations}`，装配并冻结时间切片报告 |
| GET | `time-slices/{id}` | 读取切片报告 |
| GET | `time-slices/{id}/replay` | 以原观测集合复算并比较切片结果 |
| POST | `slice-snapshots` | `{time_slice, minute}`，把可靠切片冻结为预演快照 |

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `timeslice`。正式自动化测试套件留待后续。
