# BASELINE — GOAL-20261209-P2-SHARD-CONVERGENCE-A

- 基线：`origin/master b89447ec8`（2026-12-09），worktree `../wt-20261209-p2`，分支 `zcode/p2-shard-convergence-a-20261209-b89447ec`
- 复现命令（逐文件）：
  `pytest -p no:cacheprovider -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE <目标文件集>`
  （env：JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development LLM_API_KEY=test-key-not-real ADS_FORCE_OFFLINE=1）
- 本地逐文件复现（2026-12-10）：**42 failed / 220 passed**（两批合计：37+5）
  - 任务书清单全部复现；另有两例任务书未单列：`tests/test_adr_numbering.py::test_adr_title_number_matches_filename`、`tests/quality/test_quality_manifest_gate.py::test_gate_report_contract` —— 一并纳入（同文件同域）。
  - `tests/integration/test_quality_v3_coordination.py` 单跑**通过**；任务书所称 preflight 失败疑为全分片负载/顺序依赖，待分片复跑核实（WP9）。

## 分片归属（当前 manifest，`scripts/backend_test_shards.py`）

| 文件 | 分片 |
|---|---|
| test_adr_numbering / test_path_traversal_security / test_pytest_module_name_uniqueness / test_tool_meta_contract / test_event_loop_offload_{590_592,386,565} / test_medium_auth_tail / test_rate_limiter / test_export_geojson / test_audit_1414 / unit/gis_tool_conformance/test_live_registry_audit / unit/test_fabric_v7_planning | 1 |
| unit/test_map_command_manifest / unit/test_linked_exploration_tool_annotations / unit/test_security_p0_fixes / unit/test_tool_registry_rationalization / unit/test_session_lock_resilience | 4 |
| quality/test_quality_manifest_gate / unit/gis_tool_conformance/test_e2e_raster_ndvi_scenario / science_oracles/test_generator_contract / unit/test_specialist_carto_auditor / unit/test_runtime_v2_manifest | 3 |
| unit/test_web_crawler_untrusted / integration/test_quality_v3_coordination | 5 |
| unit/test_retrieval_eval_v6 / unit/test_be_audit_fixes / test_runtime_p2_followups | 6 |

- 说明：CI 证据 run 48089616145（commit 9a2ec2c8）之后 #2393–#2402 已合入，manifest 轮转使部分目标文件落在分片 5/6。本目标按 WP 清单修；「分片 1/3/4 两遍全绿」按当前 manifest 验收，P1 归属文件（`tests/quality/test_generated_artifact_graph.py`、`tests/test_model_metadata_registration.py`）若仍红按任务书已核对事实计为 P1 例外并披露。

## 目标文件失败清单（42 例）

- WP1：live_registry_audit×2、tool_registry_rationalization×1、tool_meta_contract×2、linked_exploration_tool_annotations×1、map_command_manifest×1
- WP2：adr_numbering×2、pytest_module_name_uniqueness×1、audit_1414_geoai_owner_binding×1
- WP3：path_traversal_security×2、web_crawler_untrusted×1、security_p0_fixes×1
- WP4：event_loop_offload_590_592×1、_386×2、_565×1
- WP5：export_geojson×4、medium_auth_tail×1、be_audit_fixes×1
- WP6：science_oracles/generator_contract×1、retrieval_eval_v6×1、rate_limiter×1、runtime_p2_followups×2
- WP7：runtime_v2_manifest×3、session_lock_resilience×2
- WP8：e2e_raster_ndvi_scenario×1、fabric_v7_planning×1
- WP9：quality_manifest_gate×2、specialist_carto_auditor×3（quality_v3_coordination 单跑绿，待分片复核）
