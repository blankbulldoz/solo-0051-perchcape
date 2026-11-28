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
| POST | `redactions` | `{rehearsal, profile}`，导出脱敏离线资料包 |
| POST | `redactions/verify` | `{bundle}`，无原档案离线验证资料充分性 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `redaction`。正式自动化测试套件留待后续。

## 脱敏离线资料包

外部支持团队没有集群身份时，维护人可以把某个预演证据导出为自包含的脱敏资料包。资料包内含脱敏快照、改写后的证据、别名表、逐字段的保留必要性矩阵和导出侧验证记录，接收方不访问原档案即可复算并核对结论。

披露范围由 `profile` 选择，三种范围的阻断结论、候选集合关系、预算变化与稳定落位顺序完全一致，区别只在身份信息的暴露面：

| 范围 | 名称/命名空间/UID | 区域、标签键值、污点 | 容量、预算、时序、模式 |
| --- | --- | --- | --- |
| `full` | 原文保留（仅封装） | 原文保留 | 原值保留 |
| `standard` | 确定性别名替换 | 原文保留 | 原值保留 |
| `minimum` | 确定性别名替换 | 按相等类令牌化（`zone-1`、`lk-1`/`lv-1`、`tt-1`） | 原值保留 |

关系保留规则（也是结论可证明性的边界）：

- 命名空间限定对象（Pod、工作负载、卷、预算）按 `(命名空间, 名称)` 分配别名；两个命名空间中的同名卷必然得到不同别名，避免撤离时错连到另一块卷。`examples/crosswater.json` 的两个 `ledger` 卷即用于复演这一情形。
- 节点区与卷允许区共享同一相等类：要么一起保留原文，要么一起令牌化为同一令牌，`volume_zone` 候选原因不变。
- 标签键、标签值、污点各自使用跨节点/Pod/预算的全局键空间，选择器匹配与污点容忍的配对关系不变。
- 容量与请求、预算阈值与期望副本、回暖与等待分钟、模式与就绪开关在所有范围都保留原值——这些数值本身就是阻断证据，必要性矩阵会标出它们不能脱敏。
- 确定性落位依赖排序结构；名称决胜键换名后总顺序保持一一对应，验证会逐跳复核替身落点与 `no_placement` 的 `attempted` 序列。

HTTP 调用：

```bash
# 导出（需要本地持有该预演档案）
curl -s -X POST localhost:8768/api/perchcape/redactions \
  -d '{"rehearsal":"<档案摘要>","profile":"minimum"}' -o redaction-minimum.json
# 离线验证（接收方，无集群身份、无原档案）
curl -s -X POST localhost:8768/api/perchcape/redactions/verify \
  -d "{\"bundle\":$(cat redaction-minimum.json)}"
```

也可以不经过服务进程，直接用命令行工具：

```bash
python3 tools/redact_bundle.py export --state-dir .perchcape-state \
  --rehearsal <档案摘要> --profile minimum --out redactions/
python3 tools/redact_bundle.py verify redactions/perchcape-redaction-minimum-*.json
python3 tools/redaction_check.py   # 隔离模式下的有界脱敏检查
```

验证报告包含 10 项检查：资料包格式与范围、跨命名空间别名隔离、脱敏快照受理与摘要、证据摘要、规则版本、逐字段复算一致、候选集合（资格与原因码）归一化一致、必要性矩阵完整、原始值泄漏扫描。任一项失败时 `ok=false`，审批人可据此缩小或扩大共享范围。
