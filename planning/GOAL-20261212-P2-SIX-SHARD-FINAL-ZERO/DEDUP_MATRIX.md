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

## 12-13 复核（并行波实际开出的 PR 与本波最终 diff 的文件重叠）

origin/master 仍为 `55aff956c`。并行波 PR：#2416（P1 启动阻断）、#2418（P3 年鉴
工作台）、#2419（P4 工作流 v6）、#2420（P5 Pi 会话分叉）、#2421（agent 代码执行）；
本波分支的 PR 为已存在的 **#2417**。

| 重叠文件 | 重叠 PR | 性质与处置 |
|---|---|---|
| `docs/quality/QUALITY_MANIFEST.md`、`quality-manifest.json`、`quality-report.json`、`generated-artifacts.json` | #2416 / #2418 / #2419 / #2420 / #2421 | 各波都会再生成的派生物；**后合者需再跑一次** `refresh_derived_artifacts.py` 的 quality 链 + 账本 `--update` |
| `docs/quality/QUALITY_REPORT.md`、`docs/catalog/execution-catalog/*` | #2421 | 同上（派生物） |
| `app/services/chat/portable_session.py` | #2420（P5） | 本波只在该惰性 import 行尾加 `# h01:allow` 标记 + 上方一段注释（零行为）；若冲突由 P5 保留其函数体改动、保留行内标记即可（去掉标记 = h01 门回红） |
| `scripts/debt_ratchet_baseline.json` | #2416（P1） | 本波**未触碰**；分片 6 的 `test_debt_ratchet` 残余依赖 #2416 合入 |

本波新增触碰面（终稿 diff 相对开局矩阵的增量，均不在任何并行 PR 的改动面内）：
`app/tools/{acceptance,session_model,turn_context,feature_proposal}_tools.py`（描述符补全）、
`app/tools/strict_schema_types.py` + `science_temporal_tools.py`、
`app/tools/diagram_symbol_tools.py`、`app/tools/print_layout_tools.py`、
`app/tools/cartographic_asset_tools.py`（补测暴露的工具面缺陷修复）、
`app/lib/gis/algorithms/{data_access,network,terrain}.py`（变体声明）、
`app/tools/local_stats.py` + `platform.py`（#2410 回归）、
`app/tools/context_revalidation_tools.py`（0122fd956 后的回归）、
`tests/conftest.py`（取消令牌表复位）、`.gitignore`（漂移脚本白名单）、
`docs/quality/findings-baseline.json`（findings 棘轮收紧；非 P1 的 Mypy/Debt 基线）、
派生物与 6 个新测试文件。
