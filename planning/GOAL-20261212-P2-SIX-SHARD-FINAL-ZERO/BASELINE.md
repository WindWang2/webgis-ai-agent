# BASELINE — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> 本波唯一基线表：基线 `55aff956c`（origin/master，含 #2411–#2415），纯净树、
> 零本波改动时实测。命令与 CI 一致（本地 `-n 2 --dist loadfile --no-cov
> --timeout=180 --timeout-method=thread -m "not perf and not cartography and
> not real_services"`）。清单：分片 1 = 491 模块，分片 2–6 = 490 模块
> （`backend_test_shards.py` 生成，/tmp/p2zero/targets-sh*.txt）。
> 日志与 junitxml：`/tmp/p2zero/baseline/sh{N}-pass{M}.{log,xml}`。
> **此后所有数字只引用本表**（旧波数字不进入本表结论）。

| 分片 | pass | 结果 | 失败集（逐案） | 两遍同集？ | 初分类 |
|---|---|---|---|---|---|
| 1 | 1 | 4 failed / 6824 passed / 30 skipped / 5 xfailed（25:25） | geocompute_v7 gpu_run_holds_without_gpu_worker；live_registry_completeness_ratchet；generated_artifact_graph test_ledger_is_current；multi_pod_turn_ownership redis_coordination | 待 pass2 | 顺序面 / 基线需重钉（P1 账差）/ 派生物 / 测试过期 |
| 1 | 2 | 3 failed / 6825 passed / 30 skipped / 5 xfailed（22:46:58 起） | live_registry_completeness_ratchet；generated_artifact_graph test_ledger_is_current；multi_pod_turn_ownership redis_coordination（gpu_run_holds 缺席） | 与 pass1 交集=3（gpu_run_holds 两遍翻转） | 稳定核：P1 账差 / 派生物 / 测试过期；gpu_run_holds = 负载序（WP7 已修） |
| 2 | 1 | （运行中） | 首次覆盖 | | |
| 3 | 1 | （待跑） | | | |
| 4 | 1 | （待跑） | 稳定核候选单跑探针：revalidation×4、binding_taxonomy×2、model_metadata×1、workflow_guards×1、import_boundaries×1、pi_abi×1、geocompute_v6_routes×1、simulation×1 红（8 文件集）；structural_perf_gates / fabric_arrow_lane / tier_guardrail / bivariate / science_oracles 单跑全绿（#2414 清偿生效） | | |
| 5 | 1 | （待跑） | quality_v3_coordination 单跑 2 failed（referenced_files 悬空 + preflight）预证 | | |
| 6 | 1 | （待跑） | gc_process_recovery×3、debt_ratchet×1、j2×1 单跑预证 | | |

## 交叉证据（单跑探针，55aff956c 纯净树）

- `tests/test_import_boundaries.py`：h01 门 2 条违规（portable_session.py:417 一处
  惰性 import）。
- preflight（`check_integration_preflight.py`）：adr_watermark 悬空
  `scripts/model_catalog_drift_check.py`；generated_staleness 2 件
  （QUALITY_MANIFEST.md/json）；generated_hand_edits 1 件（strict-tool-manifest）。
- live audit：binding_unbacked=255（>254），tool_count=686。
- debt ratchet：dict_str_any 9530 vs 基线 9484（+46；逐文件对账见 DECISIONS D9）。
