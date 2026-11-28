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

### 不确定观察与关联故障

快照里部分落区或就绪情况并不确定，单一假设不能直接当作能撤或不能撤。在 `rehearsals` 请求里附加可选 `uncertainty`，把一组“可能状态”挂到选定对象上，并把可能同源的观察归并为同一个故障（`faults`）。枚举以故障为单位同起同落，避免把两个实际联动的观察当独立变量、拼出真实集群不可能的服务状态。

```json
{"uncertainty": {"world_limit": 64, "faults": [
  {"name": "机架A", "effects": [
    {"kind": "node_offline", "target": "gull-sand"},
    {"kind": "pod_unready", "target": "estuary/beacon-1"}]}
]}}
```

效应（`effects`）有三类：`node_offline` 关闭节点、`volume_zones` 收窄卷可达区（`target` 为 `命名空间/卷名`，`zones` 必须与当前可达区有交集），二者都会移走候选放置目标；`pod_unready` 只让一个当前就绪的托管副本停止贡献可用数，仅影响预算。同一故障的效应同时生效；不同故障按子集枚举全部情形。

结论分三档：`guaranteed_safe`（保证安全，每个情形都完成全部波次）、`all_blocked`（所有情形受阻）、`inconclusive`（证据仍不足，情形间结论不同）。结果逐波给出结论与状态分布，并列明覆盖过的条件、每个情形的阻断原因和最值得补采的证据。当情形数超过 `world_limit`（默认 64）时只采样无故障、全故障与单故障代表情形，`exact=false` 并对可行情形只报上下界。已被 `pressure` 确定不可用的节点不能再作为不确定观察，否则返回 `400`。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`uncertainty`、`archive` 或 `web`。正式自动化测试套件留待后续。
