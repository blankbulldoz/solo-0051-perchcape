# 栖岬 Perchcape

栖岬以 Kubernetes 节点、Pod、卷及可用性预算快照为输入，预演计划维护中的主动撤离。按波显示目标节点、替身落位、就绪时间、可用性变化和阻断原因。值班人员可以下载证据、复算原始结论及比较输入快照。

## 启动

需要 Python 3.11 或更高版本。服务端和浏览器均无需安装第三方依赖。

```bash
python3 -m perchcape --port 8768
```

打开 `http://127.0.0.1:8768`。页面载入 `examples/estuary.json`，并填写两波示例。运行后第一波迁移 `gull-ink` 的两个托管 Pod，保留 `shore-watch`。第二波等待 4 分钟再撤离 `gull-sand`。改成 3 分钟可看到回暖之前的预算阻断。也可核对 `estuary/beacon-0` 的候选节点，查看待迁卷对落区的限制。

快照及预演证据默认写入 `.perchcape-state`，可用 `--state-dir` 指定其他目录。服务默认只监听本机。预演不读取 kubeconfig，不连接集群，不执行驱逐。

## 证据后端与迁移

证据存储有两种同接口后端，由 `--backend {auto,file,sqlite}` 选择（默认 `auto`：目录下存在 `evidence.sqlite3` 用 SQLite，否则沿用文件目录）。

- `file`：原始布局 `{snapshots,rehearsals}/{id}.json`，迁移期间保持只读可回退。
- `sqlite`：单库 `evidence.sqlite3`（WAL 模式，支持多值班进程并发读），主键仍是规范化内容的 SHA-256，所有快照/预演 ID 与文件时代完全相同。

迁移子命令（旧目录只读，绝不改写；可重复执行、中断续跑）：

```bash
python3 -m perchcape fixture  --state-dir <新状态目录> --output <旧目录副本>   # 构造演练旧目录
python3 -m perchcape migrate  --state-dir <新状态目录> --source <旧目录>       # 迁移，输出可迁/待修报告
python3 -m perchcape migrate  --state-dir <新状态目录> --source <旧目录> --fail-after 1  # 演练中断
python3 -m perchcape verify   --state-dir <新状态目录> --source <旧目录>       # 身份集合 parity 校验
```

迁移范围：内容摘要与文件名一致的证据全部可迁；无法解析或摘要不符的记录列入 `needs_repair` 不入库；预演引用的原始快照缺失时，证据仍迁入、可下载，但 `replayable=false`，复算不返回虚构结果。完整切换手册见 `docs/MIGRATION.md`。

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
| GET | `migration-status` | 当前后端、证据计数与迁移轮次 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据；缺快照时 `replayable=false`、`snapshot=null` |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果；不可复演时 `matches=null` 并给出原因 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive` 或 `web`（`all` 即这 11 项）。`migration` 单独覆盖迁移全链路（夹具、中断续跑、重复迁入、双后端 HTTP 对比）。正式自动化测试套件留待后续。

迁移端到端演练脚本（数据目录与脚本分离，以隔离模式运行）：

```bash
python3 -I scripts/migrate_verify.py
python3 -I scripts/concurrency_check.py
```
