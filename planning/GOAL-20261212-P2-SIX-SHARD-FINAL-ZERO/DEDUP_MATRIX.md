# DEDUP_MATRIX — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> open PR（开局实测）：0；open issue：0。并行波占用面按任务书「并行 prompt
> 占用面」节核对；本波计划 diff 逐文件对照。

## 本波计划触碰面 → 归属核对

| 计划触碰 | 波次归属核对 | 结论 |
|---|---|---|
| `tests/unit/gis_context/test_revalidation_scenarios.py` | 无波占用（分片残余测试=本波独占） | 本波 |
| `app/services/gis_harness/representation_binding/taxonomy.py` | 无波占用（测试分类表登记，非任何新功能域） | 本波 |
| `migrations/env.py` | P1 占 `migrations/versions/0118_*`（迁移文件）≠ env.py（基础设施） | 本波（披露） |
| `scripts/model_catalog_drift_check.py`（新增） | P5 #2412 声明未落库的合并缺陷；文件不存在于任何占用面 | 本波（披露） |
| `docs/quality/QUALITY_MANIFEST.md`、`quality-manifest.json`、`workflow-catalog.md`、`strict-tool-manifest.json`、generated-artifacts 账本 | 派生文件（pr-body-template 惯例：合并前 PR 作者再生成）；P1 占「派生文件基线」= 基线态，本波为随动再生成 | 本波 |
| `tests/test_import_boundaries.py` + `app/services/chat/portable_session.py` 一行注释 | portable_session 系 P5 新功能文件；边界条款允许「已协调的最小修复」先例（P2-F2/P3 P1-1：点名 + 可 revert 单 hunk） | 本波（跨波同步请求） |
| `tests/unit/test_pi_abi_adversarial.py`、`tests/unit/test_geocompute_v6_routes.py`、`tests/unit/test_simulation_runtime.py`、`tests/unit/test_multi_pod_turn_ownership.py`、`tests/unit/gis_tool_conformance/test_live_registry_audit.py` | 分片残余测试=本波独占 | 本波 |
| `tests/unit/test_gc_process_recovery_review.py` | 分片残余测试=本波独占 | 本波 |
| `tests/test_generated_files_journeys.py` | 分片残余测试=本波独占（#2414 曾触碰同文件，已合并） | 本波 |
| `docs/quality/SHARD_RED_LIST.md` | 任务书明授本波唯一所有者 | 本波 |
| `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/*` | 本波 | 本波 |

## 明确不触碰（并行波所有权）

- **P1**：`migrations/versions/0118_*`、`app/services/local_yearbook.py`、
  `frontend/lib/map-kit/renderer.test.ts`、`tests/unit/api_contract/test_schemathesis.py`、
  `tests/benchmarks/test_planner_runtime_perf.py`、`requirements.lock`、
  `scripts/debt_ratchet_baseline.json`、Mypy allowlist、`CHANGELOG.md`、
  `.goal-loop-ledger.md`。
  - **依赖项**：shard 6 `test_debt_ratchet`（+46）与（如上游漂移）lockfile
    freshness 属 P1 并行波补账面 —— 本波实测在案，rebase 时复核。
- **P3**：年鉴/本地制图新功能；**P4**：atlas/workflow 新功能（含
  `workflow_runtime/run_costs.py` 等的 dict_str_any 面）；**P5**：Pi 新功能
  （`app/services/chat/**` 行为面、`app/tools/**` lexicon 语料——golden 漂移
  仅测试隔离处置）。
