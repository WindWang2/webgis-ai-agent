# BASELINE — GOAL-20261206-P1 CI 门禁与派生文件清零 + Debt Ratchet 重锚

- 日期：2026-12-06 ｜ 基线 commit：origin/master `c8b93d7b4`（fetch 后实测未前移）
- worktree：`/home/kevin/projects/webgis/wt-20261206-p1`，分支 `zcode/p1-ci-gates-derived-files-debt-ratchet-20261206-c8b93d7b`
- venv：Python 3.12.15（uv），requirements-dev.txt @ requirements.lock

## 开局三读结论

1. **master 前移核对**：`fdb208fb4..c8b93d7b4` 5 个 merge（#2362/#2361/#2360/#2363/#2364），与目标「已核对事实」一致；open PR = 0。
2. **CI 证据**（gh run list --branch master）：contract run 47639740113 failure（OpenAPI snapshot 过期）；CI/CD Pipeline run 47639740185 failure（多 job 门禁红）；与「已核对事实」一致。
3. **本地复现差异（重要）**：
   - perf 覆盖契约失败 4 条，但未接线 perf 文件实测为 **3 个**：`test_partition_benchmark.py`、`test_pi_capability_epoch_perf.py`、`test_typography_perf.py`（目标只提到第一个）。
   - `test_quality_corpus_correctness_and_perf_are_both_required` / `test_closest_facility_...` 失败的根因**不是** #2361 的 apt 步骤，而是 **#2123 的 test-backend 六分片穷举发现**（`scripts/backend_test_shards.py`）把 `tests/quality`、`tests/unit/test_*.py` 字面量从 workflow run 文本里移除——`_job_run_text("test-backend")` 子串断言失真。apt 步骤插入的是 test-backend/cartography-smoke/nightly-matrix，test-perf job 无 apt 步骤。
   - 结构性能门实测：network_turn 58682>57223、no_domain_first_turn 57625>37057、schema_count 76>49+3。
   - scope 矩阵缺 1 端点：`POST /api/v1/atlas/jobs/preview-grid`（#2360）。

## 门禁红灯清单（本地复现，2026-12-06）

| WP | 红灯 | 本地复现结果 |
|---|---|---|
| WP1 | OpenAPI snapshot 过期（BREAKING=0，additive） | ✅ 复现：`tests/quality/test_api_compatibility.py::test_snapshot_matches_and_no_breaking_changes` |
| WP1 | scope 矩阵缺端点 | ✅ 复现：`tests/test_endpoint_scope_matrix.py::test_every_route_is_in_matrix`（1 端点） |
| WP2 | perf 覆盖契约 4 例 | ✅ 复现（4 failed, 39 passed） |
| WP3 | SEC-RT-01 锚点丢失 | ✅ 复现：`[SEC-RT-01] anchor 'def _validate_file_path' not found` |
| WP4 | 科学目录投影漂移 | ✅ 复现：`test_foundation_v2_infra` 2 例 |
| WP5 | g05 corpus/pin 漂移 | ✅ 复现：pin diff 1 行（f29-03-summary note） |
| WP6 | 结构性能门 3 例 | ✅ 复现（3 failed, 4 passed, 1 skipped） |
| WP7 | Debt Ratchet 超基线 | ✅ 复现：frontend_explicit_any 多文件超基线（12-05 P1 PR_BODY 记 380 条跨类别，基线自 2026-10-23 未重锚） |
| WP8 | 迁移测试 ResourceClosedError | ✅ 代码定位：`tests/test_deploy_migration_wiring.py:504` 的 `conn.execute(pg_indexes)` 在 `with engine.connect()` 块外执行（#2362 bc0cd95a0 引入）；PG 分支必然 ResourceClosedError |

## Debt Ratchet 重锚前实测（WP7，以 `scripts/debt_ratchet.py measure` 为准）

见 DECISIONS.md 的「重锚前后计数表」（subagent 审计后填写）。
