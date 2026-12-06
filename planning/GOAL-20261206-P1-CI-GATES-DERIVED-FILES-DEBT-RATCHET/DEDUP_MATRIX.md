# DEDUP_MATRIX — GOAL-20261206-P1

## 并行 wave 占用面（本轮实测 open PR = 0，2026-12-06）

| 波次 | 占用文件 | 本波触碰？ |
|---|---|---|
| P2 | `app/services/data_fabric/**`、`app/services/gis_situation/**`、`app/lib/gis/**`、`app/services/chat/{agent_pi_bridge,pi_rpc_client}.py`、`tests/benchmarks/**`（行为修复） | 否（`test_partition_benchmark.py` 仅在契约测试登记 lane，不改该文件） |
| P3 | `app/api/routes/atlas_jobs.py`、`app/services/atlas_batch/**`、`frontend/components/atlas/**`、`frontend/e2e/**`、对比度主题 | 否 |
| P4 | `app/services/workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**` | 否 |
| P5 | `app/services/chat/model_runtime/**`、`pi_usage_ledger.py`、`pi_strict_hygiene.py`、`app/tools/**`、`app/api/routes/{session_model_views,project_usage}.py` | 否 |

## 本波文件所有权（目标书指定）

`.github/workflows/**`、`tests/quality/**`、`tests/quality/snapshots/**`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`、`docs/science/*.md`、g05 pin 文件、`scripts/debt_ratchet_baseline.json`、`tests/test_ci_perf_coverage_contract.py`、`tests/test_deploy_migration_wiring.py`、`CHANGELOG.md`、`.goal-loop-ledger.md`、`planning/GOAL-20261206-P1-*/**`。

## 本波实际触碰的额外文件（非禁区、无人占用，WP7 收敛所需）

| 文件 | 依据 |
|---|---|
| `tests/quality/structural_baselines.json` | 目标书 WP6 允许 STRUCTURAL_UPDATE_BASELINES=1（基线文件归 WP6） |
| `tests/test_ci_perf_coverage_contract.py` | 目标书所有 |
| `tests/acceptance/gis_agent/fixtures/task_scenarios/scenarios.json` | g05 pin 文件（目标书所有） |
| `docs/quality/certifications/SECURITY_CONTROLS.md` | WP3 锚点更新的派生认证表（生成器输出，归 WP3） |
| `app/lib/quality/security_manifest.py` | WP3 清单锚点本体（SEC-RT-01 锚点必须在此更新；无并行 wave 占用） |
| WP7 收敛涉及的 app/**（非禁区）与 frontend 测试文件、scripts/** | 目标书 WP7 明确要求（补日志/注解/TypedDict/拆分），验收清单第 10 条允许「frontend/** 仅限 WP7 的测试文件类型化」 |

## 冲突风险评估

- 无 open PR；master `c8b93d7b4` 与目标基线一致；未触碰任何禁区文件（验收第 10 条会以 `git diff --name-only` 复核）。
