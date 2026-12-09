# Quality Manifest（自动生成）

> 本文件由 `python scripts/gen_quality_manifest.py` 从各 registry 与测试引用索引派生，请勿手改。唯一事实源：ToolRegistry / AlgorithmRegistry / CapabilityRegistry / ArtifactTypeRegistry / RecipeRegistry 与 tests/ 源码本身。

- Manifest 版本：**2**
- 内容指纹：`4e237e8fbdfb8914…`

## 总览

| section | total | 静态测试引用 | findings |
|---|---|---|---|
| tools | 685 | 658 | 170 |
| algorithms | 274 | 198 | 4 |
| capabilities | 215 | 142 | 0 |
| artifact_types | 24 | 23 | 1 |
| recipes | 166 | 166（conformance 由 workflow 闸保护） | 0 |

## 描述符富化闸（ADR-0103，可执行工具）

| field | coverage | threshold | status |
|---|---|---|---|
| side_effect | 100% | 95% | PASS（缺 2） |
| tags | 98% | 95% | PASS（缺 11） |
| latency_class | 100% | 95% | PASS（缺 0） |
| memory_class | 100% | 95% | PASS（缺 0） |
| capabilities | 79% | 95% | FAIL（缺 143） |

**gate: FAIL**（`total=685`）

## 行为化覆盖与 findings 棘轮（Quality V2）

- 工具行为证据：dispatch **320** / mention 338 / none 27（dispatch 覆盖率 47%）
- findings 棘轮：**FAIL**（dispatch 下限 163，当前 320；active waivers 0，过期 0，被豁免 findings 0 —— 豁免项仍在上方法量清单中可见）
  - 违规：`ALGO_HEAVY_NO_VARIANTS` 当前 4 > 基线 1
  - 违规：`ARTIFACT_TYPE_UNTESTED` 当前 1 > 基线 0
  - 违规：`TOOL_DESCRIPTOR_INCOMPLETE` 当前 143 > 基线 0
  - 违规：`TOOL_UNTESTED` 当前 27 > 基线 8

## Findings（派生线索，非缺陷判定）

> 静态引用 ≠ 行为覆盖。findings 只回答"哪里没有任何测试证据"，修复优先级需结合 02-coverage-risk-map 的风险分级。

### TOOL_UNTESTED（27）

- `habitat_suitability_analysis`（medium）— registered tool without any static test reference
- `modelops_model_history`（medium）— registered tool without any static test reference
- `resolve_field_semantics`（medium）— registered tool without any static test reference
- `sample_random_points`（medium）— registered tool without any static test reference
- `sample_stratified_points`（medium）— registered tool without any static test reference
- `sample_systematic_grid`（medium）— registered tool without any static test reference
- `support_transform_inspect`（medium）— registered tool without any static test reference
- `ts_smooth_gapfill`（medium）— registered tool without any static test reference
- `vector_change_proposal_rebase_preview`（medium）— registered tool without any static test reference
- `webgis_coordop_cancel`（medium）— registered tool without any static test reference
- `webgis_coordop_status`（medium）— registered tool without any static test reference
- `webgis_diagram_symbol_apply`（medium）— registered tool without any static test reference
- `webgis_diagram_symbol_inspect`（medium）— registered tool without any static test reference
- `webgis_diagram_symbol_plan`（medium）— registered tool without any static test reference
- `webgis_exploration_view_update`（medium）— registered tool without any static test reference
- `webgis_field_contract_assess`（medium）— registered tool without any static test reference
- `webgis_field_contract_result`（medium）— registered tool without any static test reference
- `webgis_model_catalog`（medium）— registered tool without any static test reference
- `webgis_print_layout_capabilities`（medium）— registered tool without any static test reference
- `webgis_print_layout_inspect`（medium）— registered tool without any static test reference
- `webgis_print_layout_pages`（medium）— registered tool without any static test reference
- `webgis_print_layout_preview`（medium）— registered tool without any static test reference
- `webgis_print_layout_propose`（medium）— registered tool without any static test reference
- `webgis_session_budget_status`（medium）— registered tool without any static test reference
- `webgis_session_model_status`（medium）— registered tool without any static test reference
- `webgis_symbol_asset_create`（medium）— registered tool without any static test reference
- `webgis_symbol_layer_preview`（medium）— registered tool without any static test reference

### TOOL_DESTRUCTIVE_UNTESTED（0）

（无）

### TOOL_DESCRIPTOR_INCOMPLETE（143）

- `check_batch_collection`（low）— missing descriptor fields: capabilities
- `cluster_stability`（low）— missing descriptor fields: capabilities
- `delivery_capabilities`（low）— missing descriptor fields: capabilities
- `density_edge_diagnostic`（low）— missing descriptor fields: capabilities
- `geoai_prompt_artifact_inspect`（low）— missing descriptor fields: capabilities
- `geoai_semantic_zero_shot`（low）— missing descriptor fields: capabilities
- `get_data_delivery`（low）— missing descriptor fields: capabilities
- `get_generated_file`（low）— missing descriptor fields: capabilities
- `get_impact`（low）— missing descriptor fields: capabilities
- `inspect_edit_constraints`（low）— missing descriptor fields: capabilities
- `interpolation_block_cv`（low）— missing descriptor fields: capabilities
- `list_generated_files`（low）— missing descriptor fields: capabilities
- `materialize_dataset`（low）— missing descriptor fields: capabilities
- `materialize_remote_raster_asset`（low）— missing descriptor fields: capabilities
- `modelops_cancel_inference`（low）— missing descriptor fields: capabilities
- `modelops_check_compatibility`（low）— missing descriptor fields: capabilities
- `modelops_compare_results`（low）— missing descriptor fields: capabilities
- `modelops_estimate_resources`（low）— missing descriptor fields: capabilities
- `modelops_evaluate_model`（low）— missing descriptor fields: capabilities
- `modelops_inspect_model`（low）— missing descriptor fields: capabilities
- `modelops_inspect_provenance`（low）— missing descriptor fields: capabilities
- `modelops_list_models`（low）— missing descriptor fields: capabilities
- `modelops_model_history`（low）— missing descriptor fields: capabilities
- `modelops_publish_layers`（low）— missing descriptor fields: capabilities
- `modelops_record_metrics`（low）— missing descriptor fields: capabilities
- `nearest_facility`（low）— missing descriptor fields: capabilities
- `preview_data_delivery`（low）— missing descriptor fields: capabilities
- `project_exchange_export`（low）— missing descriptor fields: capabilities
- `project_exchange_export_plan`（low）— missing descriptor fields: capabilities
- `project_exchange_import`（low）— missing descriptor fields: capabilities
- `project_exchange_import_inspect`（low）— missing descriptor fields: capabilities
- `project_exchange_import_plan`（low）— missing descriptor fields: capabilities
- `project_exchange_inspect`（low）— missing descriptor fields: capabilities
- `read_coverage_subset`（low）— missing descriptor fields: capabilities
- `revalidate`（low）— missing descriptor fields: capabilities
- `submit_data_delivery`（low）— missing descriptor fields: capabilities
- `topology_check_run`（low）— missing descriptor fields: capabilities
- `topology_check_status`（low）— missing descriptor fields: capabilities
- `topology_finding_detail`（low）— missing descriptor fields: capabilities
- `topology_findings_list`（low）— missing descriptor fields: capabilities
- `topology_repair_preview`（low）— missing descriptor fields: capabilities
- `topology_ruleset_configure`（low）— missing descriptor fields: capabilities
- `trajectory_query`（low）— missing descriptor fields: capabilities
- `vector_change_proposal_create`（low）— missing descriptor fields: tags,capabilities
- `vector_change_proposal_diff`（low）— missing descriptor fields: tags,capabilities
- `vector_change_proposal_list`（low）— missing descriptor fields: tags,capabilities
- `vector_change_proposal_rebase_preview`（low）— missing descriptor fields: tags,capabilities
- `vector_dataset_provision`（low）— missing descriptor fields: capabilities
- `vector_feature_edit_commit`（low）— missing descriptor fields: capabilities
- `vector_feature_edit_history`（low）— missing descriptor fields: capabilities
- …另有 93 条，见 quality-manifest.json

### CAPABILITY_NO_PRODUCER（0）

（无）

### CAPABILITY_NO_CONFORMANCE（0）

（无）

### ALGO_NO_CONFORMANCE（0）

（无）

### ALGO_HEAVY_NO_VARIANTS（4）

- `data.linked_exploration.preview`（medium）— memory_cost=high but no backend_variants scale windows
- `network.temporal_accessibility`（medium）— memory_cost=high but no backend_variants scale windows
- `network.temporal_route`（medium）— memory_cost=high but no backend_variants scale windows
- `terrain.cost_distance`（medium）— memory_cost=high but no backend_variants scale windows

### ALGO_SEED_POLICY_CONFLICT（0）

（无）

### ALGO_PRODUCTION_NO_UNCERTAINTY（0）

（无）

### ARTIFACT_TYPE_UNTESTED（1）

- `event_table`（medium）— artifact type without any static test reference

## 已知边界

- 本清单只做静态引用发现；行为正确性由各 lane（unit / oracle replay /
  cartography closed-loop / perf / chaos）保证，见 docs/quality/。
- recipes 的行为闸由 workflow conformance（test_workflow_guards）与
  gen_workflow_catalog 字节一致性闸保护，此处不重复展开。
