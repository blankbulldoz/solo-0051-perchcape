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

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `evidence`。正式自动化测试套件留待后续。

### 证据完整性检查（`evidence`）

`python3 -m perchcape --quick evidence` 在一次性临时目录中起真实 HTTP 服务，
针对历史档案的复算与下载做稳定可重跑的验证，故障材料只写入该临时目录，
结束即清理，不影响 `--state-dir` 中的既有档案。检查覆盖：

- **成功录入**：冻结快照、同输入仅排序变化时摘要一致、相同方案重复提交返回同一档案、
  下载附件头（`Content-Disposition`/`no-store`/`nosniff`）与在线复算一致；
- **新快照不污染旧档案**：同名节点 UID 变化在 `compare` 中识别为 `replaced`，
  新快照产生独立档案，旧档案的 bundle 与 replay 仍绑定旧原件；
- **四类读取路径显式分类**（对快照文件和档案文件分别注入）：
  - 旧原件可读：摘要自洽、快照/档案配对闭合、复算一致；
  - 缺件（删除文件）：HTTP `404`，错误含"找不到"；
  - 文件不完整（截断、空文件、半截 JSON）：HTTP `409`，错误含"无法解析"；
  - 错误替换（同名复建快照或另一份档案顶名）：HTTP `409`，错误含"摘要/规则版本不同"；
- **看似正常的列表**：写入残留（`tmp.*`、非 `.json`）不进清单，64 位十六进制命名的
  故障件会出现在 `GET rehearsals` 列表中，逐件打开时按不完整归类；
- **并发**：18 个读取/下载/复算线程与 6 个相同提交线程并发，只有一个档案标识、无异常；
- **规则版本边界**：构造一份以旧 `ruleset` 合法归档的记录，bundle 下载仍自洽，
  但 replay 在复算边界以 `409` 拒绝——两份材料各自摘要正确并不构成可复算的有效一对。

### 下载件的离线独立复算

`--audit-bundle` 不启动服务，只读取 `GET rehearsals/{id}/bundle` 落盘的 JSON，
用标准库和包内公开函数重算摘要、再跑一遍试算并核对配对，输出逐项布尔结论：

```bash
# 数据目录与脚本目录分开；-I 隔离当前目录，防止下载件中植入的 json.py 被 import
python3 -I -c "import sys; sys.path.insert(0, '/opt/perchcape'); \
  from perchcape.__main__ import main; main()" \
  --audit-bundle /data/evidence/perchcape-xxxx.json --identity <64位摘要>
```

退出码 `0` 表示证据链核实通过；`1` 时输出机器可读的失败类别
（`missing` 缺件、`incomplete` 文件不完整、`malformed` 结构不完整、`conflict` 错误替换）。
