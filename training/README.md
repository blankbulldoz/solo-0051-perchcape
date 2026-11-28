# 栖岬 12 分钟培训演练材料（内置集群）

三场演练共用一份快照，输入不变、结论可复算。主持人串场步骤、标准答案与决策判据见
[`主持人答案页.md`](./主持人答案页.md)。

## 文件清单

| 文件 | 作用 | 如何导入 |
| --- | --- | --- |
| `cluster-snapshot.json` | 内置集群快照（Schema 1，5 节点 / 2 区 / 1 个限定东区的卷） | `POST /api/perchcape/snapshots` |
| `case-1-primary-plan.json` | **材料一·主案**：无压力，两波撤 host-a → host-b，`completed` | bundle 内含原快照；按 `evidence.inputs` 重放 |
| `case-2-backup-plan.json` | **材料二·备用案**：无压力，两波撤 host-a → host-c，`completed` | 同上 |
| `case-3-pressure-evidence.json` | **材料三·压力证据**：主案 + `{"offline":["host-c"]}`，第 2 波 `no_placement` | 同上 |
| `supplementary-backup-plan-under-stress.json` | 补充档：备用案 + `{"offline":["host-b"]}`，同样阻断，供答疑 | 同上 |
| `capacity-headroom.json` | 压力前后各节点空闲量对照——数值完全不变，证明失败与容量无关 | 证据参考 |
| `replay-checks.json` | 四案摘要、逐波落位、候选原因、`replay matches=true` 记录 | 主持人速查 |

## 一分钟复演

```bash
python3 -m perchcape --port 8768
# 浏览器打开 http://127.0.0.1:8768
# 1) 导入 cluster-snapshot.json
# 2) 主案 waves: [{"nodes":["host-a"],"wait":0},{"nodes":["host-b"],"wait":4}]
#    备用 waves: [{"nodes":["host-a"],"wait":0},{"nodes":["host-c"],"wait":4}]
# 3) 压力证据：主案 waves + pressure {"offline":["host-c"]}
# 4) 对每个档案 GET /api/perchcape/rehearsals/{id}/replay，应返回 matches=true
```

## 设计要点

- 卷 `journal` 只允许 `zone-east`：西区 host-d/host-e 对带卷副本恒为 `volume_zone`。
- 压力变体只标记一个东区候选 `offline`，**不使用 reserves 扣减容量**；阻断原因中不含 `resources`。
- 两案第 1 波完全一致，差异只在第 2 波目标节点，便于学员按波次观察变化。
