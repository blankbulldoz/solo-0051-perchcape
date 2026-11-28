# 栖岬 Perchcape

栖岬以 Kubernetes 节点、Pod、卷及可用性预算快照为输入，预演计划维护中的主动撤离。按波显示目标节点、替身落位、就绪时间、可用性变化和阻断原因。值班人员可以下载证据、复算原始结论及比较输入快照。

## 启动

需要 Python 3.11 或更高版本。服务端和浏览器均无需安装第三方依赖。

```bash
python3 -m perchcape --port 8768
```

打开 `http://127.0.0.1:8768`。页面载入 `examples/estuary.json`，并填写两波示例。运行后第一波迁移 `gull-ink` 的两个托管 Pod，保留 `shore-watch`。第二波等待 4 分钟再撤离 `gull-sand`。改成 3 分钟可看到回暖之前的预算阻断。也可核对 `estuary/beacon-0` 的候选节点，查看待迁卷对落区的限制。

紧急借用示例在工作台点「借用示例」，或请求 `GET /api/perchcape/example?sample=borrow` 载入 `examples/borrow-quay.json`。该快照撤离 `gull-anchor` 时普通落位即容量阻断：带卷的 `quay/beacon-0` 只能去 `gull-basin`，`quay/tide-pred` 受节点标签限制只能去 `gull-cove`，两台接收节点各自差一份资源。单独清退 `batch/harvest-alpha` 或 `batch/harvest-beta` 都不够；`quay/tide-mark` 虽是可清退名单里释放资源最多的条目，却是 tide 服务最后一个就绪副本，被 `tide-ceiling` 影响上限挡住。只有同时清退两个低优先级批处理副本才能凑齐 CPU、内存和槽位。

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

### 紧急借用

普通整波落位失败后，若请求带 `borrowing`，预演才允许从可清退名单腾挪资源；不带该字段时行为与原来完全一致。`borrowing` 形如：

```json
{
  "reclaimable": [
    {"pod": "batch/harvest-alpha", "impact": "low"},
    {"pod": "batch/harvest-beta", "impact": "low"},
    {"pod": "quay/tide-mark", "impact": "high"}
  ],
  "caps": [
    {"namespace": "quay", "name": "tide-ceiling", "selector": {"app": "tide"}, "min_available": 1},
    {"namespace": "batch", "name": "batch-ceiling", "selector": {"app": "harvest"}, "max_unavailable": 2}
  ]
}
```

可清退条目只能是托管 Pod，名单至多 16 项，`impact` 取 `low`、`medium`、`high`，默认 `low`。影响上限与维护预算同构（百分比或绝对数），在波内主动迁移之后、清退之上核对：清退后任一上限匹配服务的就绪数低于保底即拒绝该组合。求解器枚举名单子集，在所有可行组合中先最小化触及的最高影响级别（保住高影响服务），再比较清退副本数与释放的 CPU、内存总量，最后以对象标识决胜，因此相同输入得到完全相同的借用安排。被清退副本从后续波次的状态中删除且不重建，证据会列出暂时失去的就绪副本、每节点与合计释放量、落位后未占用余量，以及被否组合（含 `impact_cap` 与落位失败）的尝试记录。没有任何组合可行时整波撤销，阻断码为 `no_borrow_plan`，后续波标记未执行。预演全程离线，不读取 kubeconfig、不连接集群、不执行驱逐或删除。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`borrow`、`archive` 或 `web`。正式自动化测试套件留待后续。
