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
