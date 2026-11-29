# LEDGER — GOAL-20261129-02（进展、commit、剩余、证据）

> 恢复协议：任何上下文恢复先读本文件 + `git log --oneline -20` + `git status`，再续作。

## 状态快照（随实现更新）

- 分支：`zcode/goal-spatial-query-views-20261129-20261129T140039Z`
- worktree：`/home/kevin/projects/webgis/webgis-spatial-query-views-20261129T140039Z`
- BASE_SHA：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`
- 阶段：**审计+台账完成，进入 WP0/WP1 实现**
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

按 PLAN.md 顺序：WP0 → WP1 → WP2 → WP3 → WP4 → WP5 → WP6 → review×3 → 门禁 → PR。
（细化进度见下方 append-only 日志。）

## 日志（append-only）

- [2026-11-29T14:00Z] 审计+台账完成，开始 WP0。
