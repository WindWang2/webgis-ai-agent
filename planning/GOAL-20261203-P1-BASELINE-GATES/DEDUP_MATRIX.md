# DEDUP MATRIX — 与开放 PR 的文件占用对照

- 实测时点：2026-12-04，基线 `ca20baee6`。
- `gh pr list --state open` → **空**。任务书列的 6 个开放 PR 全部已合并入 master：
  - #2345 `fix/master-ci-baseline-20261203`（pypdf 锁、依赖边界、ruff 15 文件）→ 已合并（d7c16abef）
  - #2344 `goal-gis-task-to-model-evolution`（曾占 `.goal-loop-ledger.md` 等）→ 已合并（9ec9c9991）
  - #2343 `goal-autonomous-geodata-supply`（曾占 api-docs/snapshots/task_data_supply/data_fabric）→ 已合并（e53c687d7）
  - #2346 `fix/journey-id-collision-20261203`（e2e journey registry 漂移修复）→ 已合并（90fb33ca3）
  - #2314 / #2316 / #2318 → 已合并（ca20baee6 / 5c113330b / a92abd5c4）
- 结论：**无开放 PR，零文件占用冲突**。任务书「边界」中针对开放 PR 的回避条款（#2343/#2344/#2345 占用面）失效；仍维持的边界是任务书明确的跨工作流分工（见下）。

## 仍维持的边界（跨并行工作流分工，与 PR 状态无关）

| 不改 | 归属 |
| --- | --- |
| `requirements*.txt`、`requirements.lock`、`pyproject.toml` | WP4 明令不改（脚本只读） |
| `CONTEXT.md` 的 Workflow 条目 | P4 |
| `docs/PI_UPSTREAM_COMPAT_MATRIX.md` | P5 |
| `tests/unit/test_pi_native_surface.py` | P5（xfail 台账只标注） |
| `docs/cartography/RENDER_EXPORT_PARITY.md`、`app/services/raster_cartography_converter.py` | P3 |
| 3 个旅程测试断言本体（本 PR 只摘环境行/注释） | 任务书 WP1 约束 |
| 共享 `.goal-loop-ledger.md` | 只写本目录 LEDGER.md |

## 本 PR 预计触碰面（自查无重叠）

- tests/integration/test_pi_*_journey*.py（22 文件环境行）、tests/integration/test_pi_stub_llm_journeys.py、tests/integration/test_pi_composition_journeys.py、tests/survey_sampling/test_api_routes.py、tests/test_cors_prod_startup_audit.py、tests/test_medium_memory_leaks.py
- docs/catalog/execution-catalog/*（生成产物）、docs/adr/0301|0305|0308|0309|0310|0311、docs/cartography/renderer-parity-matrix.md、docs/技术方案说明书.md、docs/gis-harness.md、CHANGELOG.md、docs/quality/XFAIL_LEDGER.md
- scripts/xfail_ledger.py、scripts/check_dependency_consistency.py、tests/test_xfail_ledger.py、tests/test_dependency_consistency.py
- .github/workflows/production.yml、.github/workflows/contract.yml
