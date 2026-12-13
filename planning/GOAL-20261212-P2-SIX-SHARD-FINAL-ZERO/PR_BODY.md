# PR: p2(GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO): 六分片终验归零——分片 4 稳定核 + 分片 1/3 残余 + 分片 2 首测 + 分片 5 golden 漂移 + 派生物 staleness + harness 顺序独立性 + 红灯清单重写

> 状态：骨架（终验数据回填后定稿）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO 任务书（P2 基础完善波：在
  `55aff956c` 上对六个后端分片做终验——每分片 CI 命令本地两遍 + 逆序一遍，
  逐例分诊清零残余，重写 `docs/quality/SHARD_RED_LIST.md`）。
- Baseline：`origin/master @ 55aff956c`（2026-12-12，含 #2411–#2415）。
- Dedup：open PR 0 / open issue 0；P1 占迁移 0118、local_yearbook.py:887、
  renderer.test.ts、Schemathesis、性能面、`requirements.lock`、Mypy / Debt
  Ratchet 棘轮、派生文件基线；P3 占年鉴 / 本地制图新功能；P4 占 atlas /
  workflow 新功能；P5 占 Pi 新功能（DEDUP_MATRIX 逐文件核对）。

## 根因与证据（Problem Evidence）

（终验后回填：六分片基线表 → 终验表；逐例 DECISIONS D1–D…）

## 改动清单（Architecture & Files）

（终验后回填：逐文件修复表）

## 跨波同步请求（可 revert 单 hunk）

- `app/services/chat/portable_session.py` 一行 `# h01:allow` 注释（P5 域文件）：
  ADR-0216 h01 零容忍门（含函数级懒导入）vs doctor 探针的路由表 introspection
  —— 门契约自带的逃生口 + `test_import_boundaries.py` 登记表同步。零行为。
- （可能追加）

## 验证命令与输出摘要（Test Evidence）

（终验后回填：六分片三组摘要、鉴权/边界、棘轮前后值、ruff、派生物 diff）

## Review 意见与清偿（Independent Review）

（回填）

## 风险与回滚（Compatibility & Rollback）

（回填）

## Out of Scope

- 不合并 PR，不等线上 CI。
- debt_ratchet +46 / lockfile freshness（若上游漂移）→ P1 并行波所有权面（在案披露）。
