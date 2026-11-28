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

## 采集来源边界

两支采集团队可以输出不同形状的快照，受理管道把三个职责拆成可分别演进的边界，全部位于 `perchcape/ingest/`：

| 职责 | 模块 | 可替换接入点 |
| --- | --- | --- |
| 来源转换：采集形状 → Schema 1 | `ingest/sources.py`、`ingest/adapters/` | `SourceAdapter` 与 `Registry`，注册即接入新团队 |
| 快照规范化：校验、去重、稳定排序、引用闭合 | `ingest/normalization.py` | `Normalizer`；规范化结果唯一决定内容指纹 |
| 对象身份核对：增删、变更、同名复建 | `ingest/lineage.py` | `LineagePolicy.is_recreation`，默认按 UID 判定 |

来源适配层拒收时抛出 `errors.SourceRejected`（仍是 `InputError`），错误体携带 `source` 与可选 `field`，可定位到采集来源；HTTP 仍返回 400。`snapshot.py` 与 `difference.py` 保留为兼容门面，旧导入、错误文案与 Schema 1 指纹不变。`Archive(store, ingestion=...)` 可注入自定义管道；请求中的 `source` 字段用于选择适配器，缺省走原生 Schema 1 恒等适配器。

`examples/sources/` 由 `tools/make_source_fixtures.py` 从示例快照派生四份证明输入，`python3 -m perchcape --quick intake` 通过生产接口展示是哪个职责决定结果：

- `reorder.json`：仅列表顺序变化，规范化后指纹与原快照相同——重排是等价表示，指向原快照；
- `recreation.json`：同名节点更换 UID，指纹改变且差异保留为 `replaced`——真正的对象变更不被吞掉；
- `team_b_equivalent.json`：第二支团队的不同形状，适配器转换后收敛到同一 Schema 1 指纹——来源转换不决定身份；
- `team_b_rejected.json`：被来源适配层拒绝的输入，400 响应带 `source` 定位——拒收发生在任何指纹或差异计算之前。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`intake`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive` 或 `web`。正式自动化测试套件留待后续。
