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
| POST | `inspect` | `{snapshot, pressure?, pod?, moment?}`，读容量、预算、承诺重叠或指定 Pod 的替身候选 |
| POST | `compare` | `{left, right}`，比较快照增删、变更及重建 |
| POST | `rehearsals` | `{snapshot, waves, pressure?}`，逐波试算并保存证据 |
| GET | `rehearsals` | 档案摘要列表 |
| GET | `rehearsals/{id}` | 输入及结果 |
| GET | `rehearsals/{id}/bundle` | 下载原快照与归档证据 |
| GET | `rehearsals/{id}/replay` | 以原快照与方案复算并比较结果 |

`waves` 示例 `[ {"nodes":["gull-ink"],"wait":0}, {"nodes":["gull-sand"],"wait":4} ]`。`pressure` 示例 `{"offline":["heron-shale"],"reserves":{"gull-sand":{"cpu":300}}}`。HTTP `400` 表示输入不合法，`404` 表示证据或接口不存在，`409` 表示证据完整性冲突。合法但受阻的预演以业务状态 `blocked` 进入档案。

### 维护承诺与时间窗口

平台组可在 `pressure.commitments` 中为某个案子（`case`）预留指定节点在半开时间区间 `[start,end)`（分钟）内的三维资源，字段与节点预留一致：

```json
{"commitments":[
  {"case":"case-a","node":"gull-sand","start":0,"end":3,"cpu":1800},
  {"case":"case-b","node":"gull-sand","start":2,"end":6,"memory":3800}
]}
```

节点余量把实际空闲与已有承诺分开：`free = capacity - used - 当前分钟生效的承诺`。同一节点在相邻两个窗口可重复使用余量；区间重叠时承诺按维度叠加，可能 CPU、槽位仍有富余而内存已不足。`inspect` 接受 `moment` 指定核对分钟，逐节点返回 `commitments`（生效案子）、`overlaps`（重叠区间与案子）、`commitment_segments`（承诺轨迹）与 `withdrawn_commitments`。整波落位重试失败时，`blocker.commitment_overlaps` 给出每个候选节点在该波分钟生效的案子和重叠区间，波次记录的 `commitments` 同步标注撤离目标与承接节点。

把承诺标为 `"withdrawn": true`（或缩短窗口使其早于当前分钟结束）即撤回或令其过期：撤回/过期项不参与任何余量扣减，不会留下幽灵占用，仅在核对结果中留痕；延长窗口或取消承诺后，后续波次的诊断按新台账重算。没有任何承诺时，仍走原静态 `reserves` 单次预留输入与原余量遍历。

`PROJECT_SPEC.md` 定义模型边界。规范化格式是离线快照契约，原生 Kubernetes 资源文件需要先由采集端转换。

## 验证

```bash
python3 -m compileall -q perchcape
python3 -m perchcape --quick all
```

`--quick` 通过临时目录和短生命周期 HTTP 服务运行 12 项有界主流程检查。可将 `all` 换成 `snapshot`、`compare`、`limits`、`volume`、`placement`、`budget`、`wave-run`、`plan`、`risk`、`commitments`、`archive` 或 `web`。正式自动化测试套件留待后续。
