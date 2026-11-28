"""Offline Kubernetes maintenance rehearsals."""

RULESET = 'perchcape-1'

PLAYBOOK = {
    'title': '栖岬值班交接验证',
'state_files': [
        'snapshots/*.json — 原快照，按规范化内容摘要命名',
        'rehearsals/*.json — 预演档案，绑定快照标识、方案、压力与完整结果',
        'journal.jsonl / journal.1.jsonl — 追加式操作日志，用于识别中断，不参与复算',
        'quarantine/ — 被移出正式目录的中断片段，仅留作排查',
    ],
    'long_term': [
        '保留 snapshots/ 与 rehearsals/ 下的全部 .json；两者缺一，历史预演无法复算',
        '备份必须覆盖整个状态目录，或以 evidence/export 导出的证据包为准',
        'journal 与 quarantine 可随附但不影响复算；没有它们仍能下载与复算既有档案',
        '容器镜像与 --state-dir 必须固定；不要按用户或工作目录切换状态路径',
    ],
    'steps': [
        '1. 启动容器并挂载唯一状态目录，等待 /api/perchcape/health 返回 ok',
        '2. 记录基线：快照摘要、预演标识、原快照标识与替身结论',
        '3. 正常重启：停止并启动同一实例（同一卷、同一镜像），核对三个标识与 replay 一致性',
        '4. 换实例：用同一卷启动第二个容器（不同容器名、同一镜像），核对标识与下载包一致',
        '5. 备份恢复：导出证据包，清空或使用新卷，恢复后核对标识、原快照字节与 replay 一致',
        '6. 断点恢复：停止前中断一次写入，启动后 clean 移出片段并 resume 重放对应请求',
        '7. 只绑定本机：确认监听地址为 127.0.0.1，端口只发布到宿主回环地址',
    ],
}
