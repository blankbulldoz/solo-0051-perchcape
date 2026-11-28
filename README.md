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
| POST | `combined` | `{snapshot, waves, release, pressure?}`，发布与维护合跑并给出维护起点 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

### 发布合跑

发布同事会在节点维护前分批更换副本。`combined` 接收 `release`，其中 `at` 是已约定发布时刻，`batches` 是发布批次：

```json
{"release": {"at": 0, "batches": [
  {"name": "beacon", "ready": 4, "pods": ["estuary/beacon-1"]}
]}}
```

`ready` 是该批发布替身在维护时钟上的绝对就绪分钟。发布替身与维护替身争用同一容量账本：`ready` 之前仍占用目标节点，但不计入任何预算的就绪数。结果给出 `recommended`——在已约定发布时刻之后，发布与维护同时执行仍能守住每条预算下限的最早维护起点；`attempts` 列出试算过的起点及各自阻断原因，`conflicts` 列出同时出现在发布与撤离名单并因此只滚动一次的 Pod。

同一动作单独执行通过、与另一动作重叠执行才突破下限时，`combined` 会用推迟起点暴露这一点。两个只差 `ready` 的例子：

- `ready: 2` → `recommended: 2`，第 0、1 分钟因 `budget` 阻断。
- `ready: 4` → `recommended: 4`，第 0、3 分钟因 `budget` 阻断。

同一分钟发生两个动作时结果稳定：发布先行、维护随后，状态每次都由冻结快照重新推导，`POST combined` 重复提交得到同一档案。省略 `release` 时行为与原有 `POST rehearsals` 完全一致。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`combined`、`archive` 或 `web`。正式自动化测试套件留待后续。
