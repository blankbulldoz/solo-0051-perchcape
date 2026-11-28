# 栖岬 Perchcape

栖岬以 Kubernetes 节点、Pod、卷及可用性预算快照为输入，预演计划维护中的主动撤离。按波显示目标节点、替身落位、就绪时间、可用性变化和阻断原因。值班人员可以下载证据、复算原始结论及比较输入快照。

## 启动

需要 Python 3.11 或更高版本。服务端和浏览器均无需安装第三方依赖。

```bash
python3 -m perchcape --port 8768
```

打开 `http://127.0.0.1:8768`。页面载入 `examples/estuary.json`，并填写两波示例。运行后第一波迁移 `gull-ink` 的两个托管 Pod，保留 `shore-watch`。第二波等待 4 分钟再撤离 `gull-sand`。改成 3 分钟可看到回暖之前的预算阻断。也可核对 `estuary/beacon-0` 的候选节点，查看待迁卷对落区的限制。

「工单求解」标签页载入 `examples/tidegate.json` 与 `examples/tidegate-ticket.json`：必撤 `dock-a`、`dock-b`，锁定 `dock-a` 为首波，可选里要凑够 2 个，最晚第 6 分钟收尾。求解会选 `moor-a`、`moor-b`（后者多等一次回暖），并说明 `dock-c` 为什么不能先撤——它一撤就会占掉 `dock-b` 里 `ledger-0` 在河东区最后的卷兼容落点。生成的波次会填回手填表单，可继续改写。

快照及预演证据写入 `.perchcape-state`，可用 `--state-dir` 指定其他目录。服务默认只监听本机。预演不读取 kubeconfig，不连接集群，不执行驱逐。

## 本地输入与接口

输入为栖岬 Schema 1 JSON，样例列出节点、工作负载、Pod、卷和维护预算集合。节点和 Pod 有稳定名称及采样 UID。CPU 用毫核，内存用 MiB，等待和回暖用分钟。Pod 标签决定适用的维护预算，`node_selector`、`tolerations`、`volumes` 分别限制节点标签、污点和卷可达区。`managed`、`daemon`、`pinned` 分别代表托管、有原机常驻职责和不可撤离的 Pod。

以 `/api/perchcape/` 为前缀：

| 方法 | 路径 | 请求与结果 |
| --- | --- | --- |
| GET | `example` | 本地示例 |
| GET | `example-ticket` | 本地停机工单示例：`{snapshot, ticket}` |
| POST | `snapshots` | 上传 Schema 1，获得稳定摘要 `id` |
| GET | `snapshots/{id}` | 读取已冻结快照 |
| POST | `inspect` | `{snapshot, pressure?, pod?}`，读容量、预算或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| POST | `solves` | `{snapshot, ticket, limits?, pressure?}`，从停机工单生成波次并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |
| GET | `solves` | 工单求解档案摘要列表 |
| GET | `solves/{id}`、`.../bundle`、`.../replay` | 工单结果、下载与复算，语义与预演一致 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

### 停机工单求解

`ticket` 把工单拆成必撤批次与可选候选，在 `deadline` 分钟内排成波次：

```json
{
  "label": "停机工单 4711",
  "deadline": 6,
  "first_wave": {"nodes": ["dock-a"], "wait": 0},
  "required": [{"nodes": ["dock-a"]}, {"nodes": ["dock-b"]}],
  "optional": {"candidates": ["dock-c", "moor-a", "moor-b"], "count": 2}
}
```

- `required` 的每一批整批撤离，可一批多节点；所有批次必须完成。
- `optional` 只需从候选里选够 `count` 个。目标先最大化可选完成数，再取最晚替身就绪最早的排法，同分时保留先找到的那条并尝试合并相邻可选波。因此多等一次回暖仍能在窗口内多撤节点时，方案会主动等待。
- `first_wave` 锁住已经约好的首波：它的节点必须整批属于工单，`wait` 固定不变；首波若推不进窗口，直接判为不可行。
- `deadline` 以“最后一个替身就绪的分钟”计，可跨 0 分钟波次累计；窗口余量即 `deadline - 就绪分钟`。
- `limits` 形如 `{"ms": 2000, "steps": 500000}`，缺省 2000 毫秒 / 500000 步。

结果里的 `status` 是结论本身，不是 HTTP 状态：

| `status` | 含义 |
| --- | --- |
| `solved` | 搜索穷尽，返回的就是该目标下的最优波次 |
| `infeasible` | 搜索穷尽，窗口内确实没有可行波次 |
| `partial` | 到达时间或步数上限，但已带回可用方案；未证明最优 |
| `unknown` | 到达上限且尚无方案，不能据此断言无解 |

`solved` / `infeasible` 只在搜索穷尽时出现，对应 `search.exhausted` 为真。`partial` 时再看 `search.complete`：为真表示方案已凑够可选目标，只是没被证明最优；为假表示可选目标还没凑够、继续求解可能更多。`plan.required` 交代必撤完成数与缺失节点，`plan.optional.detail` 逐候选给出 `selected`、`conflicts_required`（单独可撤，但会占掉后面必撤节点最后的卷兼容落点）、`swapped`、`possible` 或 `blocked` 及阻断码，`plan.window` 给出收尾分钟与余量。`solves/{id}/replay` 复算会同时报告归档时与本次的 `exhausted` 标志；受上限截断的运行可能停在不同的位置，因此复算一致性只在穷尽时才有保证。

手填 `waves` 的 `POST rehearsals` 入口保持不变，两条入口并列；工单生成的波次可以载入工作台后手改再跑。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`ticket` 或 `web`。正式自动化测试套件留待后续。
