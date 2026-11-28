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

## 主实例与只读交接实例

主实例按上面的方式启动，持续接收新快照与新预演。旧预演的查阅由独立的只读
实例提供，它不写任何文件，只提供某个**已发布版本**里的证据：

```bash
python3 -m perchcape --readonly-release /srv/perchcape/release-root --port 8769
```

发布通过发布工具完成，它不与任何运行中的服务进程共享状态：

```bash
# 从主实例证据目录冻结指定档案（及其原快照）为发布包并切换 current
python3 -m perchcape.release_tool publish \
  --root /srv/perchcape/release-root \
  --state /srv/perchcape/primary-state \
  --rehearsal <档案摘要> [--rehearsal ...]

# 采纳主实例导出的单份证据包，生成叠加在新基线之上的发布
python3 -m perchcape.release_tool adopt \
  --root /srv/perchcape/release-root --bundle bundle.json

# 查看每个版本的校验结论与激活记录
python3 -m perchcape.release_tool status --root /srv/perchcape/release-root

# 退回前一有效版本
python3 -m perchcape.release_tool rollback --root /srv/perchcape/release-root
```

`current` 是原子切换的符号链接。发布前对发布包做闭包校验：清单摘要、清单
列出的文件集合、逐文件摘要、每份档案引用的原快照都必须在包内，且用包内的
原快照复算必须得到包内的历史结果。上述任一项失败时 `current` 保持不动，旧
证据继续可查；需要换版本时用 `rollback`，它会重新校验目标版本后再切换。

只读实例的接口是主实例接口的只读子集，另外多出两个导出入口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `release` | 当前提供的版本标识、清单与校验结论 |
| GET | `evidence` | 汇总导出，含全部档案、原快照、摘要与复算结果 |
| GET | `rehearsals/{id}/evidence` | 单份可离线复算的合规证据 |

写入类请求（`POST snapshots`、`POST rehearsals` 等）返回 `405`。只读实例的
`rehearsals` 列表只包含当前发布版本内的档案；未采纳的新档案返回 `404`。
下载的合规证据可用 `python3 -m perchcape.release_tool verify-export --file
<下载文件>` 在离线环境重新复算。

`deploy/` 提供两个实例的 systemd 单元、环境变量文件与容器编排，`deploy/README.md`
说明发布成功的判定。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
sh deploy/verify-release
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `release`。`release` 会启动一个主实例和一个只读实例，验证新建档案在主实例产生、辅助实例分批采纳、只读班组导出并复算合规证据、不完整的发布包被拒绝且旧证据继续可查、以及退回前一有效版本。正式自动化测试套件留待后续。
