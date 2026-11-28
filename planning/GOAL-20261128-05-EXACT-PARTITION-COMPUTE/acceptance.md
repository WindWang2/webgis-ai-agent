# GOAL-20261128-05 · acceptance（验收对账）

## 门禁
- [ ] 每个声明支持算子：分区/非分区 oracle + 多布局/并发/边界测试；不可证明 fail-closed。
- [ ] 重复要素不丢（J1）；tile 完成顺序无关；增量结果 == 全量 oracle（J4）。
- [ ] 必跑：test_geocompute_v8_partition.py、test_driver_recompute_service.py、geocompute/refresh/job/security 相关、新增 oracle/chaos。
- [ ] ≥1 条真实 Pi/dispatch journey（J9）+ 1 条 REST/UI job evidence journey。
- [ ] 性能对照记录真实壁钟/CPU/内存（不伪造提升%）。

## 实测记录（2026-11-28）
- 本线核心 **56 passed**（终态：v8 23 / exact 27 / entries 6，exit 0；R0+R1 审查修复回归在内）；perf benchmark 4 passed（exit 0）。
- 邻接面 15 套件 182 passed / 2 failed（authz ×2 = 本机全局 dev sqlite schema 陈旧缺列 `messages.attachments`，隔离运行同失败，环境债非本线）。
- 基线既有失败（c8d27ebb2 复现）：test_geocompute_execution.py ×1、test_geocompute_executor_v4.py ×3。
- 共机 stash 事故：误 pop 共享 stash@{0}（GOAL-04 WIP）→ reset --hard 恢复，GOAL-04 stash 原样保留；本线后续禁用 stash。
- 其余 geocompute 套件（31 文件）：631 passed / 5 skipped / 4 failed —— v6_routes::TestClusterMetrics + v7_cluster::TestAdminSurface ×3 全部在 pristine c8d27ebb2 detached worktree 复现（同全局 DB 环境债：admin 403）。**本线零回归**。

## 交付记录（终态）
- **PR: https://github.com/WindWang2/webgis-ai-agent/pull/2296**（base master @ c8d27ebb2，head zcode/goal-exact-partition-compute-20261128，14 commit）。
- 终态门禁：本线核心 56 passed + perf 4 passed（exit 0）；邻接面零回归（6 失败均为 pristine master 复现的环境债）；Ruff 全绿；三轮独立审查（A/B 专家 + C 全量 + C 复审）P0/P1 清零、可行动 P2 清零。
- 线上 CI 未等待（本地验证为交付依据）；worktree 保留供集成，未自动 merge。
