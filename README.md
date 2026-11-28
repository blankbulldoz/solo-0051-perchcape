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

输入接受栖岬 Schema 1 或 Schema 2 JSON，样例列出节点、工作负载、Pod、卷和维护预算集合。节点和 Pod 有稳定名称及采样 UID。Schema 1 的 CPU 用毫核、内存用 MiB（无单位整数），等待和回暖用分钟；Schema 2 把 CPU/内存改为带单位资源量（如 `{"amount":"2.4","unit":"core"}`，CPU 单位 `m`/`core`，内存 `MiB`/`GiB`），并为每个 Pod 显式给出 `volume_binding`：`absent`（确认无卷）、`unknown`（未取得绑定，须补采）、`bound`（已采绑定）。Pod 标签决定适用的维护预算，`node_selector`、`tolerations`、`volumes` 分别限制节点标签、污点和卷可达区。`managed`、`daemon`、`pinned` 分别代表托管、有原机常驻职责和不可撤离的 Pod。迁移细节见 `docs/schema-migration.md`。

以 `/api/perchcape/` 为前缀：

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| GET | `example` | 本地示例 |
| POST | `snapshots` | 上传 Schema 1 或 Schema 2，获得稳定摘要 `id` 与 `collection_required` |
| POST | `snapshots/upgrade` | `{snapshot}`，把 Schema 1 确定性升级为 Schema 2，老证据原样保留 |
| POST | `snapshots/supplement` | `{snapshot, bindings}`，为须补采快照补录卷绑定，恢复可预演状态 |
| GET | `snapshots/{id}` | 读取已冻结快照 |
| GET | `snapshots/{id}/lineage` | 读取来源老证据、原单位与迁移/补采血缘 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建（资源量按基准单位等价比较） |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据；仍有 `unknown` 绑定时返回 400 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照、来源血缘与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
python3 -I scripts/verify_migration.py
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查（含 `migration` 迁移工作流）。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`migration` 或 `web`。`scripts/verify_migration.py` 以生产接口跑 43 项 Schema 1→2 迁移验收，覆盖无歧义迁移、须补采恢复、单位等价、重建识别、血缘追溯与复算一致性。正式自动化测试套件留待后续。
