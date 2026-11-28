# 栖岬 · 双实例部署配置

本目录提供维护主实例与只读交接实例的独立部署配置。两者共用同一份代码，
但使用不同的数据目录、启动参数与写入权限：

| 实例 | 角色 | 状态目录 | 写入 | 启动 |
| --- | --- | --- | --- | --- |
| 主实例 | 接收新快照与新预演 | `/srv/perchcape/primary-state` | 是 | `perchcape-primary.service` |
| 辅助实例 | 只读查阅已发布旧预演 | `/srv/perchcape/release-root`（只读挂载） | 否 | `perchcape-readonly.service` |

辅助实例的数据目录 `release-root` 由发布工具维护，服务进程只读打开：

```
release-root/
  current -> releases/<release-id>      一次性原子切换
  releases/<release-id>/release.json
  releases/<release-id>/snapshots/<id>.json
  releases/<release-id>/rehearsals/<id>.json
  packages/<package-id>/                发布工具的工作副本
  activations.json                      发布 / 回退记录
```

## 发布流程

1. 主实例按常规接收快照并生成预演档案。
2. 从主实例导出单份证据包（`GET rehearsals/{id}/bundle`）。
3. 发布工具 `package` 把选定档案与其原快照冻结为发布包。
4. `activate` 完整校验发布包（清单摘要、文件集合、逐文件摘要、原快照闭合、
   逐档案复算），全部通过后以一次 `rename` 原子切换 `current`。
5. `verify-live` 以辅助实例自己的 HTTP 接口确认它正在提供的版本标识与证据
   集合，并确认每份档案都带有原快照。

**发布成功的判定**：`current` 指向新版本、已安装版本重新完整校验通过、辅助
实例 `/api/perchcape/release` 报告的版本标识等于新版本、其证据列表等于发布
清单，并且每份档案的 `/bundle` 都带有与其 `inputs.snapshot` 相同的原快照。

发布工具 `publish` 把这四项合并成一个判定：任一项不成立即返回非零，并把
`error` 写到标准错误；此时 `current` 仍未切换。

## 回退

`rollback` 在切换前重新完整校验目标版本，并把 `publish` / `rollback` 都写入
`activations.json`。若新包不完整（缺文件、字节被改、缺原快照、复算不一致），
`activate` 在指针移动前失败，`current` 保持不变，旧证据继续可查；需要换回
上一版本时执行 `rollback`。

## 采用主实例的新档案

主实例持续接收新预演，辅助实例按批次采纳：

```bash
curl -s http://<主实例>/api/perchcape/rehearsals/<id>/bundle > bundle.json
python3 -m perchcape.release_tool adopt --root /srv/perchcape/release-root --bundle bundle.json
```

`adopt` 以当前 `current` 为基线，把采纳的档案与原快照合并成新发布包；旧档案
原样保留。只有结果、没有原快照的采纳包会被拒绝。

## 文件

- `perchcape-primary.service` — 主实例单元
- `perchcape-readonly.service` — 辅助实例单元（`ProtectSystem=strict`，
  仅 `release-root` 可读）
- `release.env` — 两个单元共享的路径与端口
- `compose.yaml` — 容器编排，发布根以 `:ro` 挂载给辅助实例
- `../Dockerfile` — 两个实例共用的镜像
- `verify-release` — 一次发布 + 回退的操作验证脚本
  （等价于 `python3 -m perchcape --quick release`）

## 只读边界

辅助实例在数据层与服务层同时受限：

- 服务进程没有可写状态目录，发布根在 systemd 中通过 `ReadOnlyPaths` /
  `ProtectSystem=strict`（容器中为 `:ro`）只读打开；
- 所有非 `GET` 请求返回 `405`，没有导入、比对或预演入口；
- 只提供 `current` 指向的版本内的证据，未采纳的新档案返回 `404`；
- `rehearsals/{id}/bundle`、`rehearsals/{id}/evidence` 与 `evidence` 导出
  都同时携带原快照、档案与复算结果，不存在只有结果的下载；
- 服务期间若已发布文件被改动，该请求返回 `409`，而不是提供未经校验的字节。
