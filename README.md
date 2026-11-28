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
| POST | `imports` | 导入原生 Kubernetes 清单，返回 Schema 1 快照与转换发现 |
| POST | `imports/decisions` | 对导入发现做受理或重开决定 |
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

## 离线导入原生清单

采集团队可以直接交一套原生 Kubernetes JSON，而不必手工抄成 Schema 1。导入器读取 Node、Pod、Deployment/ReplicaSet/StatefulSet/DaemonSet/Job、PodDisruptionBudget、PersistentVolume 与 PersistentVolumeClaim（支持单对象、数组和 `v1/List`，可传多个文件或整个目录）：

```bash
python3 -m perchcape --import-manifest path/to/manifests --notes path/to/notes.json \
  --output report.json
```

清单推不出来的预演参数放在采集说明里：未绑定 PVC 的可挂载区（`volume_zones`）、工作负载回暖时长（`workload_warmup`）、个别 Pod 的模式覆盖（`pod_modes`）、快照标记（`label`）和自由附言（`comments`）。说明中的每个取值都会在报告里留下 `*_from_notes` 发现，便于追溯。

报告含三部分：通过同一 Schema 1 契约校验的 `snapshot`、逐条 `findings`（级别、原因、可回到原文件的 `locator`）和 `status`。无法无损转换的对象不会伪造数据：无区可推的卷被省略并剥离 Pod 引用、控制器链断裂或节点缺失的 Pod 转为 `pinned` 或省略、含 `matchExpressions` 的 PDB 省略，全部记为 `error` 级发现并将状态置为 `review`，退出码为 3。维护人员核对原清单后可按发现 ID 受理：

```bash
python3 -m perchcape --import-manifest path/to/manifests --accept <finding-id> ...
```

HTTP 接口提供 `POST /api/perchcape/imports`（`{"documents":[...], "notes":{...}}`）与 `POST /api/perchcape/imports/decisions`（受理或重开发现）。`examples/imports/tidepool` 是一套真实结构的小清单及等价手工快照，`examples/imports/review-case` 覆盖各类有损转换；`--quick import` 会验证两者的预算、落区结论与受理流程。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`archive`、`web` 或 `import`。正式自动化测试套件留待后续。
