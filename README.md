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
| POST | `handovers` | `{rehearsals:[id…], label?}`，冻结选择并生成内容摘要清单 |
| GET | `handovers` | 交接清单摘要列表 |
| GET | `handovers/{id}` | 轻量核对视图：成员路径、字节数与 SHA-256，不含包体 |
| GET | `handovers/{id}/package` | 去重共享快照的 ZIP 交接包，支持 `Range` 断点续传 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突，`416` 表示字节区间无法满足。合法但受阻的预演以业务状态 `blocked` 进入档案。

## 批量交接包

值班交接需要一次带走多份档案时，在工作台勾选档案或调用 `POST handovers`。清单在创建瞬间冻结并以内容摘要标识：相同选择（顺序无关）得到同一清单，之后演练继续写入不会改变清单范围。每个被引用的快照只打包一次，多份档案共用时不重复占用传输额度。

- `GET handovers/{id}` 是小包快速核对视图，只返回成员清单、各自字节数和 SHA-256，无需下载包体即可判断接收范围。
- `GET handovers/{id}/package` 返回确定性、无压缩的 ZIP，响应带 `Accept-Ranges: bytes`。中断后用 `Range: bytes=起点-` 续传；区间越界返回 `416` 与 `Content-Range: bytes */*`，需要时可按同一清单重新整包构建，字节逐位一致。
- 清单创建与每次取包都会重读全部成员：档案缺失为 `404`，快照或档案无法解析、摘要漂移为 `409`，不会用过期缓存掩盖损坏。
- 包内 `handover.json` 记录成员哈希，`verify_handover.py` 是自包含校验器。接收者执行 `python3 verify_handover.py 交接包.zip` 即可证明成员收齐且摘要闭合；加 `--replay 档案id` 可仅凭包内共享快照与栖岬规则库独立复算任一档案。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`handover` 或 `web`。正式自动化测试套件留待后续。
