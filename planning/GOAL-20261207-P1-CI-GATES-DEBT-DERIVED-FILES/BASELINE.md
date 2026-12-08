# BASELINE — GOAL-20261207-P1 CI 门禁、债务与派生文件清零

基线：origin/master `4a73b6787`（2026-12-07，含热修 #2378）。worktree：`wt-20261207-p1`，分支 `zcode/p1-ci-gates-debt-derived-files-20261207-4a73b678`。

## 红灯清单（开局实测）

| # | 门禁 | 症状 | 证据 |
|---|------|------|------|
| 1 | contract 工作流「OpenAPI snapshot」 | `tests/quality/test_api_compatibility.py:49` 快照过期（additive 未显式刷新；BREAKING=0） | run 47830187089 / 47839297511 |
| 2 | Debt Ratchet Gate | except_silent 444>442（schedules.py L580 +1；geoparquet_adapter +1 归 P2）；unannotated_defs 2201>2184（+17：workflow_hooks×5、workflow_schedules×9、usage_ledger×1、schedules×1、webhooks×1）；pct 8.58>8.55；dict_str_any 10820>10769 | run 47830187201；本地 `debt_ratchet.py check` 复现 |
| 3 | Lockfile Freshness (Backend) | dependabot #2374–#2377 改 requirements.txt 约束后 lock 未重编译，diff 非空 | CI dependency-audit job |
| 4 | Dependency CVE Audit | filelock 4.2.8 命中 6 条 CVE（修复版 4.3.0/4.2.12） | CI 审计输出 |
| 5 | Performance Regression Gate | `QS-hotspot-significance-geometry_line` fallback tier expected degraded, got minimal | SHARD_RED_LIST §二.C（审定级） |
| 6 | GIS_MANIFEST_STRICT 逃生开关 | runtime_manifest.py:782-787 降级分支 + main.py:421 注释 + docs 5 处文案 | rg 实测 |
| 7 | real-provider 旅程 | tests/integration/test_continuation_real_provider.py 未接入 nightly | production.yml nightly-matrix |
| 8 | CHANGELOG | 最新节 [0.1.8]，缺 [0.1.9]（c8b93d7b4..4a73b6787 共 14 条 first-parent 合并） | CHANGELOG.md |
| 9 | 共享台账 | planning/ 下 12-06 的 5 个 GOAL 目录等在 .goal-loop-ledger.md 无完结行 | grep 实测（WP9 时精确计数） |

## Debt Ratchet 12-06 波重锚值（本轮 ×0.9 目标的分母）

| 类别 | 重锚值 | ×0.9 目标 |
|------|--------|-----------|
| except_silent | 442 | ≤397（data_fabric 6 处除外，归 P2） |
| unannotated_defs | 2184 | ≤1965 |
| unannotated_defs_pct | 8.55 | ≤7.69 |
| dict_str_any | 10769 | ≤9692 |
| assertless_tests | 68 | ≤61 |
| frontend_explicit_any | 383 | —（P3 占用 frontend/** 全禁，维持基线，见 DECISIONS D2） |
| god_modules | 19 / 55630 行 | —（10% LOC = 5563 行拆分超本波范围，维持基线，见 DECISIONS D2） |

## 并行占用面（不得触碰）

- P2：六个分片残余失败测试及产品修复、`app/services/data_fabric/**`、`docs/quality/SHARD_RED_LIST.md`
- P3：atlas、`frontend/**`、`.github/workflows/quality-e2e.yml`
- P4：`app/services/workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**` 行为（仅注解/except 收窄）
- P5：`app/services/chat/model_runtime/**`、`pi_*`、`app/tools/**` 行为（仅注解/类型）
