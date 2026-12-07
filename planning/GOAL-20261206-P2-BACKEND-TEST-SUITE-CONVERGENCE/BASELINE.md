# BASELINE — 2026-12-06 origin/master c8b93d7b4

## 环境事实
- 本地 Python 3.12.15（uv venv，与 CI PYTHON_VERSION=3.12 一致）；rsvg-convert/pdftoppm/ogr2ogr 已装。
- 分片命令（CI 口径）：`python scripts/backend_test_shards.py --shard N --output F` → `pytest -n auto --dist loadfile --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE @F`（本地迭代用 --no-cov 替代 --cov）。
- perf gate 命令（CI 口径）：18 个基准文件 `-m perf --no-cov --timeout=180 --timeout-method=thread -q`。
- 本地每分片 482 模块（共 2892）。分片归属按本地清单实测（与 goal 文本的分片编号略有出入，以本地为准）。

## 失败文件 → 本地分片映射
- shard 3：test_api_auth_required(WP2)、test_field_compute_review_v1(WP2)｜P1 所有：test_security_regression、test_ci_perf_coverage_contract×4
- shard 4：test_backend_sdk_v3×2(WP1)、test_mapspec_store(WP1)、test_gis_situation_compile_diff×2(WP1)、test_audit4_catalog_and_discovery×2(WP1)、test_tool_retrieval_v4(WP1)、test_import_boundaries(WP1)、test_label_authoring_model(WP1)、test_memory_governance×2(WP1)、test_review_core_low_boundaries(WP1)、test_data_fabric_security_v2(WP2)、test_ruleset_repair_g31×3(WP3)、test_geocompute_executor_v4(WP3)
- shard 5：test_gis_lib_registries×2(WP1)、test_data_contracts_v2×3(WP1)、test_issue_2233_fabric_data×2(WP1)、test_file_adapters_v2(WP1)、test_composition_template_assets_db(WP1)、test_streaming_lifecycle(WP3)｜P1 所有：test_api_compatibility、test_endpoint_scope_matrix、test_structural_perf_gates
- shard 6：test_data_fabric_optimizer_v5×12(WP1)、test_turn_settlement_seam×3(WP3)、test_foundation_v2_infra×2(P1 所有)
- shard 1/2：CI run 47639740185 未见失败行

## WP4 性能基准域（本主 agent 直修）
- 根因已证：`f1a53effb`（SEC 加固）引入 `cache_owner_isolated`——owner 域 `anonymous` 按设计不入复用库；两处基准（test_data_control_plane_v5::test_dag_50_and_100_node_completion_and_reuse、test_geobench_v3::test_executor_reuses_nodes_on_second_identical_run）以匿名身份执行 → 第二遍 0 复用。修复=基准以显式 caller 身份执行（不弱化 SEC 不变量）。已验证 2 passed（第一遍）。
- planner 指纹（test_planner_runtime_perf::test_manifest_same_content_recompile_keeps_memo）单独跑绿，疑全量集顺序耦合——待完整 perf 命令复验。
