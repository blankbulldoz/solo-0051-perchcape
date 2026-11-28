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
| POST | `rehearsals` | `{snapshot, waves, pressure?, storage?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。`storage` 示例 `{"grants":[{"volume":"estuary/soundings","zone":"河西"}]}`，表示假定该卷已允许在该区挂载，用于复核建议。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

### 存储解锁建议

当整波因卷区无法落位时，`blocker.storage` 说明要让本波可落位所需的最少存储授权，而不只是逐节点列出冲突卷。

- `recommended.changes`：每项是 `{volume, zone, pods}`，即“允许该卷在该区挂载”，并列出因此获得可达节点的 Pod。多组 Pod 共用一块卷时只记一次变更，`pods` 会同时列出它们。
- `recommended.authorizations`：可直接回传给 `rehearsals.storage.grants` 的授权集合，包含此前已生效的部分，用于试算验证。
- `recommended.targets` / `recommended.moves`：按这组授权实际走完本波时的落点与迁移，和复算结果一致。
- `alternatives`：同样大小的等价备选授权，例如另一块卷换个区也能解锁。
- `unreachable`：无论怎样放宽卷都仍不能使用的目标节点及其余留理由（污点、容量、选择器、停调度），以及任何授权都救不回的 Pod。
- `policy`：试算上限（变更数、备选数、已考察组合）以及是否被截断。截断时建议可能不是全局最少。

`inspect` 对无法安置的带卷 Pod 也返回同样的 `storage` 建议。工作台在阻断详情里展开建议，并提供“按此授权复算本波”按钮：它带着 `authorizations` 重新发起预演，成功的复算会作为新档案保留。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 11 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive` 或 `web`。正式自动化测试套件留待后续。
