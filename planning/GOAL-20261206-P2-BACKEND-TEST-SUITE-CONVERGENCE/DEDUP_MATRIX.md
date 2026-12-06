# DEDUP MATRIX — 与并行波次的占用面切分（2026-12-06）

| 面 | 本目标（P2 收敛） | P1（ci-gates-derived-files-debt-ratchet） | P3 | P4 | P5 |
|---|---|---|---|---|---|
| `.github/workflows/**`、`tests/quality/**`、snapshots、`scripts/debt_ratchet*`、`CHANGELOG.md` | 不碰 | 独占 | 不碰 | 不碰 | 不碰 |
| `tests/test_ci_perf_coverage_contract.py`、`tests/test_deploy_migration_wiring.py` | 不碰（本目标无改动） | 独占（实测 P1 worktree 正在改 test_ci_perf_coverage_contract.py） | — | — | — |
| P1-owned 既有红：test_security_regression、test_ci_perf_coverage_contract×4、test_api_compatibility、test_endpoint_scope_matrix、test_structural_perf_gates、test_foundation_v2_infra×2 | 不修；SHARD_RED_LIST 记 cross-wave 所有 + 证据 | 由 P1 PR 清零（其 worktree 已在改对应面） | — | — | — |
| `app/api/routes/atlas_jobs.py`、atlas_batch、frontend | 不碰 | — | 独占（实测 P3 worktree 正在改 atlas_jobs.py） | — | — |
| `workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**` | 不碰 | — | — | P4 独占 | — |
| `chat/model_runtime/**`、`pi_usage_ledger.py`、`pi_strict_hygiene.py`、`app/tools/**`、`routes/{session_model_views,project_usage}.py` | 不碰 | — | — | — | P5 独占 |
| `app/services/chat/agent_pi_bridge.py`、`pi_rpc_client.py` | **本目标独占**（WP3 最小修复） | — | — | — | 不碰 |
| `app/services/data_fabric/**`、`app/lib/gis/**`、`gis_situation/**`、`routes/report.py`、`temporal_media/**`、`geocompute/**`、`tests/benchmarks/**` | **本目标独占**（WP1/WP4） | — | — | — | — |

## open PR / issues 核查
- 2026-12-06 实测：open PR = 0，open issues = 0（无重叠）。

## 快照再生气口（本波唯一越界面，已裁决）
- `tests/quality/snapshots/openapi.json`：WP2-3 产品改名（DataImportPreviewResponse）**物理要求**再生派生快照（否则 P1-owned 的 test_api_compatibility 引入新红）。经标准命令 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` 再生；delta = 消歧还原（`app__schemas__…__PreviewResponse` → `PreviewResponse` + `DataImportPreviewResponse`）+ 基线既有陈旧补齐（AtlasGridPreviewResponse，#2361 合并时未再生）。若 P1 PR 先合并：本分支 rebase 后重跑同一命令即可收敛冲突。
