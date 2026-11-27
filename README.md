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
| POST | `rescue` | `{snapshot, waves, pressure?, catalog_doc}`，容量阻断时给出扩容临时节点报价 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 扩容救援

节点下线被容量挡住时，`POST rescue` 在维护人提供的扩容目录里寻找可申请的临时节点方案。`catalog_doc.catalog` 是整机规格数组，每项给出 `capacity`（CPU 毫核、内存 MiB、Pod 槽位）、可开区 `zones`、整机价格 `price` 与数量上限 `max_count`，可选 `labels`、`taints`；所有临时节点按 `delivery_minute` 在同一时刻一次到位，`budget_cap` 是本次报价上限（留空不封顶）。

试算不把各失败项的缺口简单相加，而是在目录上限内枚举整机组合，并复用卷区、污点、选择器与三维承载的同一套放置规则，确认被阻断波次的全部托管 Pod 都能落位。返回最低可行报价、按不同报价点给出的备选及与最低价的价差，并同时给出“缺口相加”申请及其不可执行原因。岬角示例 `examples/headland.json` 中集群空闲 CPU 总量看起来足够，但带卷 Pod 只能落在河东、还要与无卷 Pod 争槽位，缺口相加选出的单机因只能开在河西而无法执行。

- `feasible`：最低报价在上限内，`verification` 把建议节点并入快照重放原方案，确认原定波次走完。
- `over_quota`：目录能满足，但最低报价超出 `budget_cap`，`budget.exceeded` 给出需超额申请的金额，建议仍可执行。
- `catalog_infeasible`：目录本身无法满足（可开区或数量上限不够，或交付晚于阻断波），`diagnosis` 指出卷锁定区与各区硬缺口，此时不给出报价。
- `not_applicable` / `not_blocked`：阻断来自预算、固定 Pod 等非容量原因，或原方案本就未阻断。

工作台“扩容救援申请”区可载入岬角目录；提交后建议节点会并入快照并自动重放，值班人可在波次记录中核对。`python3 -m perchcape --quick rescue` 通过生产 HTTP 接口覆盖上述分支。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `rescue`。正式自动化测试套件留待后续。
