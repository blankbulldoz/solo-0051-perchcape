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
| POST | `preheats` | `{snapshot, waves, pressure?}`，按缓存、共享层、区吞吐与准备窗口安排镜像预拉 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `preheats` | 预热档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `preheats/{id}` | 预热输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |
| GET | `preheats/{id}/replay` | 以原快照与方案复算预热安排并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 镜像预热安排

维护窗口前只能给一批节点预拉镜像时，在快照中追加 `preheat` 事实，再调用 `preheats`。字段包括：

- `layers`：镜像层与大小（MiB）；`images`：每个镜像由哪些层组成，两个镜像共享的大层只在首次进入节点/区时产生流量。
- `workload_images`：托管工作负载与镜像的绑定。
- `caches`：各节点已缓存的镜像；`throughput`：每个区的区内与跨区拉取吞吐（MiB/分钟）；`windows`：各节点维护前可用的准备分钟。

规划以满足原定窗口为先，按以下次序给方案：先只在真正承接替身的节点上预热（把镜像预热到其他空闲节点对卷区受限的替身无效），再优先减少跨区拉取流量，最后减少准备耗时。同一节点对同一镜像的第二次准备因层已就位而近乎零成本。结果同时给出**不预热基线**的回暖与预算、预热后的对比（维护窗口内规避的跨区/区内流量与全周期净省），以及窗口不达标时哪项准备（追加窗口、放开区内/跨区吞吐或先补区内缓存）最值得追加的证据。就绪分钟向上取整，避免用不足一分钟的拉取提前满足预算。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`preheat` 或 `web`。正式自动化测试套件留待后续。
