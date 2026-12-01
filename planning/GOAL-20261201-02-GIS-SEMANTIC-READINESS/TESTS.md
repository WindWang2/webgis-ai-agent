# TESTS — 命令、退出码、结果

## Baseline（clean base bdda4a03c）

- `pytest tests/unit/gis_harness/test_qualification_measurement_guard.py tests/unit/test_measurement_semantics_v1.py` → 29 passed
- **基线既有红灯（非本线引入）**：`tests/unit/gis/test_platform_capabilities.py::test_extended_platform_bindings_preserve_surface_only_contract[plan_workflow_orchestration]`
  —— origin/master 的 `app/tools/batch_production_tools.py:342 webgis_batch_cancel` 等工具已注册，
  但 `app/lib/gis/algorithms/platform.py` 的 plan_workflow_orchestration 绑定清单无任何 `webgis_batch` 条目
  （`git show origin/master:app/lib/gis/algorithms/platform.py | grep -c webgis_batch` = 0）。
  证据：master 快照同构；本线未触碰该 capability。本线验证以 `-k "not plan_workflow_orchestration"` 通过（23 passed）。

## 本线各 WP

| WP | 命令 | 结果 |
|---|---|---|
| A | `pytest tests/unit/gis/test_unit_authority.py tests/unit/gis_harness/spatial_semantics/ tests/unit/test_measurement_semantics_v1.py tests/unit/lib/test_terrain_measurements.py tests/unit/dataset_semantics tests/unit/gis_harness/test_data_qualification.py` | 265 passed |
| B | `pytest tests/unit/tools/test_annotation_geodesic_oracle.py tests/test_annotation_tools.py` | 33 passed |
| C | `pytest tests/unit/dataset_semantics/test_remediation_receipt_v1.py tests/unit/tools/test_repair_readiness_recheck.py tests/data/test_data_quality_profile_v1.py tests/data/test_repair_transaction_v1.py tests/data/test_repair_plan_v4.py tests/unit/test_project_api.py` | 139 passed（含 C 新增 9） |
| D | `pytest tests/unit/dataset_semantics/ tests/unit/test_dataset_readiness_route.py tests/unit/gis/test_platform_capabilities.py -k "not plan_workflow_orchestration"` | 107+ passed（含 D 新增 13） |

（持续追加；终验执行 scripts/ci-local.sh --fast + 本线 full lane。）

## 基线既有红灯（clean origin/master 复现，非本线引入）

1. `tests/unit/gis/test_platform_capabilities.py::...[plan_workflow_orchestration]`
   —— master 的 `webgis_batch_*` 工具未进 platform binding（`grep -c webgis_batch` = 0）。
2. `frontend` typecheck：`e2e/journeys/j28-query-views.journey.ts` 3 处 TS2339
   （clean master worktree + 同一 node_modules 复现；#2314 正在修该文件）。
3. `scripts/check_generated_staleness.py`：16 项生成物 stale，clean master
   worktree 输出与本线完全一致（RELEASE_READINESS/CAPABILITY_CATALOG/
   QUALITY_MANIFEST/realtime-contract 等）。本线不集中重生成（跨线大规模 diff）。

## 本线新增测试（累计）

- WP-A：`tests/unit/gis/test_unit_authority.py` 20；`test_foot_units_wiring.py` 5
- WP-B：`tests/unit/tools/test_annotation_geodesic_oracle.py` 14
- WP-C：`test_remediation_receipt_v1.py` 7；`test_repair_readiness_recheck.py` 2
- WP-D：`test_readiness_projection_v1.py` 10；`test_dataset_readiness_route.py` 3
- WP-E：`test_execution_evidence_wiring.py` 11
- WP-F：`test_publication_readiness.py` 6
- WP-G：`test_wp10_scenarios_v1.py` 10
- WP-H：`readiness-panel.test.tsx` 6；`dataset-readiness.test.ts` 2

## 基线既有门禁红（clean origin/master 实证）

4. `scripts/debt_ratchet.py check`：god_modules 在 master 即红 ——
   `git show origin/master:app/tools/advanced_spatial.py | wc -l` = 2929，
   baseline 2842 + slack 50 = 2892（master 自身超 37 行）；registry.py=2243、
   remote_sensing.py=2731 同为 master 既有超限（本线未触碰这两个文件）。
   本线将 advanced_spatial 新增辅助提取到 `app/tools/_spatial_semantics_helpers.py`，
   净增压至 +16 行。
5. `scripts/check_dependency_bounds.py`：master 的 requirements.txt 已要求
   pypdf>=7.2.0（#2310），但 requirements.lock 仍 7.1.1 —— lock 陈旧，基线既有。
6. `scripts/check_import_boundaries.py`：master 既有 print_layout_schema.py 违规
   （本线未触碰该文件；clean base 同输出）。
7. `scripts/check_tool_descriptor_coverage.py`：capabilities 78%/missing 143
   在 clean base 同样 FAIL（本线新增工具带完整 capabilities，未加剧）。
8. `tests/test_endpoint_scope_matrix.py`：master 缺 files/print-layout 域规则 →
   矩阵 stale（10 端点）。本线重生成矩阵（生成器补域规则，机械回填 + 本线
   dataset-readiness），测试转绿（8 passed）。
9. `tests/coordinate_operations/test_review_fixes.py::TestDisplayFabricCleanup::*`（2 项）
   与 `test_kernel_and_candidates.py::TestGeometryKernel::test_staging_stream_and_verify`
   —— clean origin/master worktree + 同 venv 逐项复现；本线未触碰
   app/services/coordinate_operations 与对应测试（git diff 为空）。
