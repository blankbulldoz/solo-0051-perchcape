# 档案目录迁移到 SQLite 运行手册

本手册面向值班交接，说明如何把只读的文件证据目录迁入 SQLite，并保证已发出的快照 ID 与预演 ID 全部继续可用。

## 1. 范围

| 分类 | 判定 | 处置 | 值班台表现 |
| --- | --- | --- | --- |
| 可迁 | 文件可解析，且内容 SHA-256 与文件名（ID）一致 | 逐条 upsert 进 `evidence.sqlite3`，登记预演→快照引用 | 列表、下载、复算与切换前完全一致 |
| 待修 | JSON 无法解析（截断/损坏）或内容摘要与文件名不符 | 不入库，写入报告 `needs_repair` 与库内 `migration_counters` | 不出现在新列表；旧目录中原件保留，修复后重跑即可补迁 |
| 可回退 | 整个旧文件目录 | 迁移器只读扫描，不移动、不改写、不删除任何旧文件 | 用 `--backend file --state-dir <旧目录>` 即可起回退服务 |
| 不可复演 | 预演证据完好，但引用的原始快照缺失 | 证据照常迁入并可下载，标记 `replayable=false` | `replay` 返回 `matches=null`、`reason=missing_snapshot`，不伪造复算结果 |

身份规则没有变化：ID 仍是规范化 JSON（`canonical.encode`）的 SHA-256。SQLite 表以 `(kind, id)` 为主键，写入时复核摘要，同 ID 不同内容直接报 `IntegrityError`（HTTP 409），因此迁移与重复迁入都不可能改写既有身份。

## 2. 切换前：旧值班台读路径（保持不变）

```bash
python3 -m perchcape --state-dir .perchcape-state --backend file --port 8768
```

- 多进程读取：每个进程独立打开文件目录，无写入竞争；迁移期间迁移器不写该目录，旧值班台可持续下载既有证据。
- 读路径：`GET /api/perchcape/rehearsals`（列表）、`GET .../rehearsals/{id}/bundle`（下载）、`GET .../rehearsals/{id}/replay`（复算）。

## 3. 迁移步骤（可在线执行，无需停旧值班台）

```bash
# 3.1 （可选演练）构造含共享快照、悬挂档案、截断记录的旧目录副本
python3 -m perchcape fixture --state-dir /tmp/mig --output /tmp/mig/legacy

# 3.2 首次迁移；目标库不存在会自动建库并启用 WAL
python3 -m perchcape migrate --state-dir /tmp/mig/sqlite --source /tmp/mig/legacy

# 3.3 中断演练或真的中断后：直接重跑同一条命令，已迁条目幂等跳过
python3 -m perchcape migrate --state-dir /tmp/mig/sqlite --source /tmp/mig/legacy --fail-after 1
python3 -m perchcape migrate --state-dir /tmp/mig/sqlite --source /tmp/mig/legacy

# 3.4 parity 校验：有效身份集合必须完全一致，损坏文件单列
python3 -m perchcape verify --state-dir /tmp/mig/sqlite --source /tmp/mig/legacy
```

报告字段：`migrated`（本轮新迁）、`skipped_already_present`（重复迁入跳过）、`needs_repair`（待修清单及原因）、`not_replayable`（缺原始快照的预演）、`shared_snapshots`（被多个预演共用的快照及引用计数）。每次运行在库内 `migration_runs` / `migration_counters` 留痕，可经 `GET /api/perchcape/migration-status` 审计。

共享快照保证：快照先于预演迁入且按内容主键去重，N 个预演引用同一快照只存一份，`evidence_refs` 记录全部 N 条引用；中断发生在任意一条之后，重跑都会补齐，不会漏。

## 4. 切换后：新值班台读路径

```bash
python3 -m perchcape --state-dir /tmp/mig/sqlite --backend sqlite --port 8768
# 或默认 auto：目录下已有 evidence.sqlite3 时自动选 SQLite
python3 -m perchcape --state-dir /tmp/mig/sqlite --port 8768
```

- HTTP 路径、请求体、JSON 形状与切换前一致；外部已持有的快照/预演 URL 与 ID 无需更换。
- 多进程读取：SQLite WAL + 每进程独立连接，支持多个值班进程并发只读，写入（新证据冻结）不阻塞读。
- 悬挂档案：`bundle` 仍可下载证据本体，`snapshot` 为 `null` 且 `replayable=false`；前端复算按钮显示“缺原始快照，不可复演，证据仍可下载”。

## 5. 完成判据（列表、导出、复算对应原 ID）

`python3 -m perchcape --quick migration` 与 `python3 -I scripts/migrate_verify.py` 自动断言：

1. **列表**：新库预演 ID 集合 = 旧目录全部有效 ID（损坏文件除外），顺序无关、逐 ID 相等。
2. **导出**：对每个有效 ID，新旧两端 `bundle` 的 `evidence` 与 `snapshot` 字节级一致。
3. **复算**：对每个可复演 ID，新旧两端 `replay.matches=true` 且 `result` 完全相同；不可复演 ID 两端都明确返回不可复演状态。
4. **身份**：`verify` 输出 `all_valid_identities_preserved=true`，`missing_in_sqlite` 为空。
5. **回退**：旧目录文件数量与内容不变，`--backend file` 可立即拉起（含损坏文件名的原貌）。

## 6. 回退

任何阶段发现问题，停掉 SQLite 值班台，用第 2 节命令重新指向旧目录即可；切换后新产生的证据若也需带回文件布局，可对新库导出后按 `{kind}/{id}.json` 落回（文件后端 `put` 保留）。建议在确认一个值班周期无异常、并完成一次全量 `verify` 后再归档旧目录。
