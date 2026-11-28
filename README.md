# 栖岬 Perchcape

栖岬以 Kubernetes 节点、Pod、卷及可用性预算快照为输入，预演计划维护中的主动撤离。按波显示目标节点、替身落位、就绪时间、可用性变化和阻断原因。值班人员可以下载证据、复算原始结论及比较输入快照。

## 启动

需要 Python 3.11 或更高版本。服务端和浏览器均无需安装第三方依赖。

```bash
python3 -m perchcape --port 8768
```

打开 `http://127.0.0.1:8768`。页面载入 `examples/estuary.json`，并填写两波示例。运行后第一波迁移 `gull-ink` 的两个托管 Pod，保留 `shore-watch`。第二波等待 4 分钟再撤离 `gull-sand`。改成 3 分钟可看到回暖之前的预算阻断。也可核对 `estuary/beacon-0` 的候选节点，查看待迁卷对落区的限制。换代预演面板可载入 `examples/crossover.json` 的兼容矩阵与分批方案，查看哪些工作负载能随首批迁走、哪些要等镜像或节点组件。

快照及预演证据写入 `.perchcape-state`，可用 `--state-dir` 指定其他目录。服务默认只监听本机。预演不读取 kubeconfig，不连接集群，不执行驱逐。

## 本地输入与接口

输入为栖岬 Schema 1 JSON，样例列出节点、工作负载、Pod、卷和维护预算集合。节点和 Pod 有稳定名称及采样 UID。CPU 用毫核，内存用 MiB，等待和回暖用分钟。Pod 标签决定适用的维护预算，`node_selector`、`tolerations`、`volumes` 分别限制节点标签、污点和卷可达区。`managed`、`daemon`、`pinned` 分别代表托管、有原机常驻职责和不可撤离的 Pod。

以 `/api/perchcape/` 为前缀：

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| GET | `example` | 本地示例 |
| GET | `example/crossover` | 换代示例（快照、兼容矩阵与分批方案） |
| POST | `snapshots` | 上传 Schema 1，获得稳定摘要 `id` |
| GET | `snapshots/{id}` | 读取已冻结快照 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |
| POST | `generations` | `{snapshot, matrix, batches, rollback_floor?}`，分批换代试算并保存证据 |
| GET | `generations` | 换代档案摘要列表 |
| GET | `generations/{id}` | 换代输入及结果 |
| GET | `generations/{id}/bundle` | 下载换代证据与原快照 |
| GET | `generations/{id}/replay` | 以原输入复算换代预演并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

换代预演面向 ARM 与 x86 节点池的整体替换。维护人提供的 `matrix` 描述各池的架构、节点组件代次和节点归属，以及各工作负载主容器与注入容器的镜像架构和可接受组件代次；矩阵引用闭合校验，快照中每个节点都要归入某个池。`batches` 按批给出 `move`（工作负载迁入目标池）、`patch`（升级节点组件，当批不可落位，下一批起生效）与 `retire`（退役来源池节点）。批内工作负载逐个滚动替身并推进回暖，预算逐次核对。评估与批次结果区分两类等待：`image` 必须先准备新镜像，`component` 必须先补齐节点组件；在旧节点上升级组件若切断留存工作负载的兼容路径会被停住。每批结束后报告仍可退回的旧池余量，`rollback_floor` 是停住下限。卷落区与既有维护预算随评估、滚动和结尾可用性一起复查。`example/crossover` 演示：sounder 的注入容器只接受新组件代次，须等 `plover-bar` 补丁后才能迁；relay 的镜像只有 x86，只能暂留旧池节点。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `generation`。正式自动化测试套件留待后续。
