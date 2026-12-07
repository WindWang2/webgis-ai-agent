# PLAN — GOAL-20261206-P1

九个工作包，顺序执行，单一改动可归因；每步亲自验证。

| WP | 内容 | 状态 |
|---|---|---|
| WP1 | OpenAPI 快照（API_SNAPSHOT_UPDATE=1）+ scope 矩阵 + api-docs + 字段契约 | ✅ 快照 +116 行纯加性；矩阵 +1 行；字段契约/api-docs 12-05 已刷新（重写字节一致无 diff） |
| WP2 | perf 覆盖契约：3 个 perf 文件登记 nightly-only；两条子串断言迁移到 #2123 穷举发现口径 | ✅ 43 passed |
| WP3 | SEC-RT-01 锚点迁到 report_service.validate_report_path + 重生成 SECURITY_CONTROLS.md | ✅ 46 passed |
| WP4 | gen_science_catalog + gen_science_benchmark_manifest 重生成 | ✅ 60 passed，diff 仅注册表投影 |
| WP5 | g05 pin 重钉 + 逐条审阅（1 行，baeb9deda 有意变化） | ✅ 15 + 51 passed |
| WP6 | 结构性能门：等 subagent 增长审计 → 收敛或逐项刷基线 | ⏳ |
| WP7 | Debt Ratchet：measure 实测 → 一次性重锚 → 五类各收敛 ≥10% → baseline 下调 → check=0 | ⏳（审计 subagent 运行中） |
| WP8 | 迁移测试 with-block 作用域修复 | ✅ 26 passed；alembic heads 恰 1 |
| WP9 | CHANGELOG 0.1.8（5 条=5 merges）+ 共享台账补账（5 行=5 目录） | ✅ |
| 收尾 | 验收清单全量 + 两遍复跑 + ruff + 独立 review（subagent #3）+ PR（不合并） | ⏳ |

## 约束记忆

- 占用禁区（并行 wave）：P2 `app/services/data_fabric/**`、`app/services/gis_situation/**`、`app/lib/gis/**`、`app/services/chat/{agent_pi_bridge,pi_rpc_client}.py`、`tests/benchmarks/**` 行为修复（`test_partition_benchmark.py` 仅 lane 接线）；P3 `app/api/routes/atlas_jobs.py`、`app/services/atlas_batch/**`、`frontend/components/atlas/**`、`frontend/e2e/**`、对比度主题；P4 `app/services/workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**`；P5 `app/services/chat/model_runtime/**`、`pi_usage_ledger.py`、`pi_strict_hygiene.py`、`app/tools/**`、`app/api/routes/{session_model_views,project_usage}.py`。
- WP7 前端收敛只允许测试文件类型化（*.test.ts/tsx、frontend/test/**），且避开 atlas/workflow/e2e/对比度主题。
- 不删弱门禁断言；重锚一次性；派生文件不手改；不等线上 CI；venv 并行度 ≤2。
- 本地无 docker / 无 PG server → WP8 的 PG 分支修复以代码作用域论证 + SQLite 默认路径全链验证（upgrade head 16s 通过）。
