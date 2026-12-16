# DEDUP_MATRIX — GOAL-20261214-P5-PI-FORK-FAMILY-V2

| 对象 | 状态 | 结论 |
|---|---|---|
| open PR（执行时） | gh pr list GraphQL 瞬时 EOF；此前任务书核查为 0 | 无重叠可查即按任务书执行；PR 创建后以 base master 无其他 open p5 分叉 PR 为准 |
| issues #2428 / #2429 | 均 OPEN、无关联 PR | 本目标清偿（Closes 双写） |
| ADR-0342（12-12 P5 分叉 v1） | 已合并（#2420） | 本目标是其「已知残余」的直接清偿：absent→真实恢复点；恢复词表/拒绝词表/幂等/守卫全部复用不重建 |
| #2430/#2390 等旧 issue | #2390 已关闭（L1 残留由 #2429 接续） | #2429 修复即 #2390 L1 的完整清偿（_pending_end_turns 硬顶） |
| P1（12-14 波） | 占迁移/锁文件/CHANGELOG/债务重锚 | 本目标不新增迁移、不改锁与债务基线；lockfile-freshness 红灯按 P1 D5 结论记录（PyPI 发版时间耦合） |
| P2 / P3 / P4 | prompt/portable 下沉、分片红灯修复、GeoAI 前端 | diff 面零接触；session_fork_views.py 独立路由文件正是为了避开 P2 正在下沉的 session_model_views.py |
| 哨兵 §8（12-13 复跑） | 已合并 | 本波为口径复跑（新日期新报告），结论同向（零协议 diff、不升 pin） |
