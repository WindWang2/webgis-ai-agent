# LEDGER — GOAL-20261129-02（进展、commit、剩余、证据）

> 恢复协议：任何上下文恢复先读本文件 + `git log --oneline -20` + `git status`，再续作。

## 状态快照（2026-11-30 实现完成）

- 分支：`zcode/goal-spatial-query-views-20261129-20261129T140039Z`
- worktree：`/home/kevin/projects/webgis/webgis-spatial-query-views-20261129T140039Z`
- BASE_SHA：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`
- HEAD：见 `git log`（WP0 撞号修复 → WP1/2 契约执行 → WP3 持久化 →
  WP4a 工具/WP4b 路由/WP4c 前端 → WP5 模板 → WP6 旅程/规模/Pi/browser）
- 阶段：**WP0-WP6 全部实现并测试，进入 review×3 + 最终门禁 + PR**
- token 计量：本会话无可靠计量 → unknown（不刷量、不虚构）

## 已完成

- 2026-11-29T14:00Z 启动审计（git/worktree/PR/master SHA/Pi pin/文档/ADR 契约/基线测试）
- 探索 agent×2（backend / frontend+API）报告归档于 DEDUP_MATRIX.md 证据列
- 台账：BASELINE / OWNERSHIP / PLAN / DECISIONS / DEDUP_MATRIX（本文件）
- worktree venv：requirements.lock + dev 工具链（pytest/shapely 2.2.0/ruff 0.17.6），exit 0
- 基线：`tests/unit/test_feature_pages.py + test_layer_browse_tools.py` → **23 passed**
  （139.75s，OMP=1，worktree .venv）
- 基线故障确认：`tests/test_adr_numbering_contract.py::test_adr_numbers_are_unique` FAIL
  （`{'0306': 2}` 撞号，两条已合并并行线所致；95.17s，主 worktree 与本 worktree 同态）

## 进行中

- WP0：ADR 撞号修复（0306-project-package-exchange → 0307；本线新 ADR 顺延 0308）
- WP1：`app/services/spatial_query_views/` contract + spatial_eval + compile

## 剩余

review×3（独立 agent C）→ 最终门禁（改动范围全量 + contract tier + 前端
门禁 + 迁移/文档/能力一致性）→ PR_BODY → push + gh pr create。
测试证据全表见 TESTS.md。

## 日志（append-only）

- [2026-11-29T14:00Z] 审计+台账完成，开始 WP0。

- [2026-11-30] WP0-WP6 全部完成：
  - d67c2b758 WP0 ADR 撞号修复 + 台账
  - ee3b18127 WP1+WP2 契约/执行（36 passed）
  - d95b73bfa WP3 持久化（14 passed，迁移单头 OK）
  - 7f768aa99 WP4a 工具族（14 passed，conformance 无新增 fail）
  - 8a025d62b WP4b REST（5 passed，docs drift 3 passed）
  - b89725fa4 WP4c 前端（vitest 5 + j28 Playwright passed）
  - 4d06b7162 WP5 模板（8 passed）
  - 91bf4536b WP6 旅程/规模/Pi/browser（J1/J2 4 + J3 9 + perf 2 +
    真 Pi journey passed + j28 passed）
  - ADR-0309 撰写；vendor/pi 初始化于 pin fb0fe8235（本线消费，未改 gitlink）
