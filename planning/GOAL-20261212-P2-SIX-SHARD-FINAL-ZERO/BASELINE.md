# BASELINE — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> 本波唯一基线表：基线 `55aff956c`（origin/master，含 #2411–#2415），纯净树、
> 零本波改动时实测。命令与 CI 一致（本地 `-n 2 --dist loadfile --no-cov
> --timeout=180 --timeout-method=thread -m "not perf and not cartography and
> not real_services"`）。清单：分片 1 = 491 模块，分片 2–6 = 490 模块
> （`backend_test_shards.py` 生成，`/tmp/p2zero/targets-sh*.txt`；纯净树清单
> `pure-targets-sh*.txt` 与之逐字节相同）。
> **此后所有数字只引用本表**（旧波数字不进入本表结论）。

## 一、纯净度说明（两棵树，同一基线提交）

| 分片 | 运行树 | 纯净度依据 |
|---|---|---|
| 1、3、2 pass2 | `wt-20261212-p2`（55aff956c 检出） | 运行期间本波**零产品改动**；期间只做只读分诊与规划文档（`planning/**`，不进测试证据面）→ 与纯净树等价。分片 2 pass2 于 00:25 收尾后才落第一个产品改动 |
| 2 pass1、4、5、6 | `/tmp/wt-pure-55aff956`（55aff956c 独立 worktree，clean） | 分片 4 首个 pass1 在工作树跑到 63% 时发现本波已改产品文件（含 `sse_contracts.py`）→ 判**污染作废**，杀掉驱动，改在独立纯净树重跑（tmpfs，约快 5 倍） |

作废/无效遍（不计入）：分片 2 首个 pass1（23:19 开跑，60% 处 rc=137，会话进程组
被清理）；分片 4 首个 pass1（污染，63% 截断）。此后驱动一律 `setsid nohup`
脱离会话，单遍 `timeout 4800`，信号退出重试一次。

## 二、基线表（两遍逐案）

| 分片 | pass | 结果 | 失败集（逐案） | 与另一遍 |
|---|---|---|---|---|
| 1 | 1 | 4 failed / 6824 passed / 30 skipped / 5 xfailed（25:25） | `test_geocompute_v7_cluster::…gpu_run_holds_without_gpu_worker`；`test_live_registry_audit::test_live_registry_completeness_ratchet`；`test_generated_artifact_graph::test_ledger_is_current`；`test_multi_pod_turn_ownership::…redis_coordination` | 多 1（gpu，时序竞态） |
| 1 | 2 | 3 failed / 6825 passed / 30 skipped / 5 xfailed（32:54） | live_registry；generated_artifact_graph；multi_pod | 稳定核 3 |
| 2 | 1 | 3 failed / 5833 passed / 35 skipped（11:41，纯净树补跑） | `test_skill_api::TestSkillListAPI` ×2；`goal_repair_execution/test_runner_loop::test_delivery_loop_real_services` | 多 1（runner_loop，取消令牌泄漏） |
| 2 | 2 | 2 failed / 5834 passed / 35 skipped（40:37） | `test_skill_api::TestSkillListAPI` ×2（list_skills_empty / returns_loaded_skills） | 稳定核 2 |
| 3 | 1 | 12 failed / 5519 passed / 52 skipped / 1 xfailed（22:06） | 稳定核 11（见 pass2）+ `data_fusion_authoring/test_security::test_malicious_names_stored_raw_and_bounded_in_preview` | 多 1（同上泄漏机理） |
| 3 | 2 | 11 failed / 5520 passed / 52 skipped / 1 xfailed（22:44） | pdf_export_auth ×2；sse_contracts 词表；review_export_harness_5f cjk；findings_ratchet_gate；quality_manifest_gate；quality_v3_release；critical_auth_hardening s30；ci_workflow_governance_contract ×2；docs_no_absolute_file_links | 稳定核 11 |
| 4 | 1 | 13 failed / 5549 passed / 40 skipped（5:10） | simulation geoparquet；g02_science_oracles O12；workflow_guards；import_boundaries；binding_taxonomy ×2；pi_abi_adversarial；geocompute_v6_routes metrics；revalidation_scenarios ×4；model_metadata_registration | 同集 |
| 4 | 2 | 13 failed / 5549 passed / 40 skipped（5:00） | 同上 13 | **逐例同集** |
| 5 | 1 | 4 failed / 5780 passed / 21 skipped（6:24） | quality_v3_coordination ×2（referenced_files / preflight）；`test_planning_v3_scenarios::test_p1a_real_registry_metadata_check`；`test_local_stats_data::test_local_stats_tools_registered` | 同集 |
| 5 | 2 | 4 failed / 5780 passed / 21 skipped（5:57） | 同上 4 | **逐例同集** |
| 6 | 1 | 6 failed / 7701 passed / 24 skipped（5:45） | debt_ratchet；`test_generated_files_journeys::test_j2_cancelled_delivery_never_mints_url`；gc_process_recovery_review ×3；`data_operations/test_scale::test_scale_300k_csv_bounded_memory_honest_counts` | 同集 |
| 6 | 2 | 6 failed / 7701 passed / 24 skipped（5:43） | 同上 6 | **逐例同集** |

**基线去重失败 42 例**（分片 1=4、2=3、3=12、4=13、5=4、6=6）：两遍逐例同集的
稳定核 39 例（3+2+11+13+4+6）+ 只在其中一遍出现的顺序/时序型 3 例
（分片 1 gpu_run_holds、分片 2 runner_loop、分片 3 fusion security）。

## 三、基线未复现的既有披露项（取证，不改）

- `pi_surface_metrics::test_golden_surface_quality_gate`（12-12 红灯清单 §三 C 披露的
  golden 语料面漂移）：分片 5 纯净两遍均未失败；单跑、`-n 2`、与 lexicon 域相邻文件
  配对共 4 组均绿。本波给 11 个工具补 `tags` 后再跑 lexicon/surface/ABI/conformance
  相关 369 例全绿。结论：本基线无可复现证据，不改、不隔离，留证。

## 四、交叉证据（55aff956c 纯净树单跑）

- `tests/test_import_boundaries.py`：h01 门 2 条违规（`portable_session.py` 一处函数级
  惰性 import）。
- preflight（`check_integration_preflight.py`）：adr_watermark 悬空
  `scripts/model_catalog_drift_check.py`；generated_staleness 2 件
  （QUALITY_MANIFEST.md/json）；generated_hand_edits 1 件（strict-tool-manifest）。
- live audit：binding_unbacked=255（> 上限 254），tool_count=686。
- debt ratchet：dict_str_any 9530 vs 基线 9484（+46；P4 +29 / P5 +12 / #2410 +5）。
- findings：43 条（TOOL_UNTESTED 27、TOOL_DESCRIPTOR_INCOMPLETE 11、
  ALGO_HEAVY_NO_VARIANTS 4、ARTIFACT_TYPE_UNTESTED 1），自 11-18 起即超基线。
- workflow-catalog.md 指纹漂移 101 行；strict manifest 再生成预演零字节差；
  `ruff check app/ tests/ main.py manage.py` exit 0。
