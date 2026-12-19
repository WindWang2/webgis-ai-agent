# PR: p2: 后端分片红灯清单残余归零（十个基线同红测试 + worker 崩溃根因 + 负载顺序相关失败）+ 六分片收尾与红灯清单重写

## 来源（issue / 文档债 / 任务书）

- 目标来源：P2 goal 任务书「把 docs/quality/SHARD_RED_LIST.md（12-18 版，基线 b828b3f90）里仍无归属的残余逐项清零」，WP1–WP8 八个工作包。
- Baseline：`origin/master @ fe917e044`（2026-12-19 实测；任务书写作时为 e0d31b89，执行时已前移 1 个合并 = #2471/#2470 World Bank SSRF 修复落库，其文件面仍按 P3 占用不碰）。
- Dedup：open PR 0（#2469/#2470 已合并）；open issue 0。12-17 夜间六波（#2463/#2464/#2465/#2466/#2467/#2468）与 #2462 已在基线内——红灯清单成员因此重排（③⑤ 已被 #2464 顺带修复，本波零改动确认）。

## 根因与证据（Problem Evidence）

1. **十个基线同红的成员重排与逐项清偿**：
   - ③ `test_spawn_tool_description_documents_role_budgets` / ⑤ `test_merge_decisions_appended_by_ts_with_source_annotation`——**已被 #2464（P6，2bd92b941）顺带修复**（role 预算行回接工具描述 / date-bomb 用例重写为 ts 排序不变式）；当前头部定向 28 / 23 passed，本波零改动。
   - ④ `test_alembic_env_imports_every_table_module`：`migrations/env.py` 静态 import 清单缺 `approval_countersign` / `ramp_editor`（#2458 引入模型；运行时 walk_packages 兜底不满足静态 AST 契约）。修复 `migrations/env.py:95-96`（ADR-0346 注记）→ 3 passed。
   - ①② `test_mutation_parity_corpus[workbench_state_stale_cas_superseded|user_cas_superseded]`：golden 过期——18cbfdd5c（12-15，基线内）按契约改 superseded 回执（message 明示 revision + correction_hint `(M)` + `code: VALIDATION_ERROR`，status=superseded 前缀不变）。`ZCODE_PARITY_GENERATE=1` 重钉，diff 恰为该三类行（4+/2-），实现零改动 → 74 passed。
   - ⑥ `TestOpenApiCompatibility::test_existing_short_schema_names_preserved`：产品命名冲突——#2458 新增 `ramp_editor_schema.PreviewResponse` 与 data_preparation 同名，FastAPI 消歧把**既有**短名改写为全限定长名。修复：新类改名 `RampEditorPreviewResponse`（schema 1 处 + routes 5 处）+ `API_SNAPSHOT_UPDATE=1` 显式刷新快照（90/90 行）→ 既有短名与 `$ref` 恢复，57 passed。
   - ⑦ `test_ubiquitous_language_adr_section_attribution`：8a9ade987（#2458）新增术语表 section 未进归属矩阵。补 `"Ramp Editor & Approval Countersign": "0346"`（标题按 docs/adr/0346 核验；正则捕获裸 `&`）→ 9 passed。
   - ⑧⑨ `test_runtime_chaos_pi` 两例：产品 F5 skip 契约被 10d8ebd6b（#2428，基线内）从空 dict 收紧为显式 `{"skipped": True, "reason_code": "abort_skip_wrong_session"}`（`app/agent_pi_bridge.py:2889`），测试断言滞后。断言同步为**完整结构化载荷**（比旧断言更强；abort RPC 缺席 / fail_all_pending 未调 / warning 双 sid 断言原样）→ 16 passed。
   - ⑩ `test_no_evidence_is_not_ready_with_explicit_violations` + #11 `test_preflight_full_pass_on_master` + #12 `test_ledger_is_current`：同根派生物漂移（`gen_quality_manifest.py --check` 检出 QUALITY_MANIFEST 输入面变化）。按依赖序 `gen_quality_manifest.py` → `gen_quality_report.py` → `check_generated_staleness.py --update` 再生；manifest/report/artifactgraph/preflight/release 五闸定向 **24 passed**。review 指出 artifact_graph 对 manifest  inputs 声明不完整（未显式覆盖 tests/ 与全部 registry），该依赖图缺口归 P1 派生工具链后续补齐，本波不把漂移单独归因于某一提交。
2. **WP4 rerank ×3（12-18 版清单 C 类「两棵树定向均绿」）：跨文件顺序污染，非负载**——根因为**预热线程 × fail-fast 守卫的 TOCTOU**：lifespan 经 `run_in_executor` 预热 `warm_embedding_retriever`（`app/main.py:464`），预热线程落在夹具间隙时绕过 per-test 的 `_offline_embedding_model` 守卫（`tests/conftest.py`），真实 SentenceTransformer 从本地缓存加载并**永久驻留进程级 `_embed_state["model"]`**；此后合成 registry 检索拿到真实语义分（"unrelated matter" × cont_tool ≈ 0.704 → injected reason 被跳过；'detfit analysis' × aaa_tool 4.99 > zzz_tool 4.63 → 精确序翻转）。单文件稳定绿 = 进程内首试即被守卫拦下 + 60s 记忆化。修复（只改测试夹具，断言零改动）：根 conftest 基线钉 `GIS_TOOL_SURFACE_WARMUP=0` 从源头关闭后台预热；`_reset_chat_engine_singletons` 与 victim 文件 autouse `_isolated_embedding_state` 均持 `_embedding_state_lock` 复位 `_embed_state`。定位链：55 文件电池复现 → 六轮二分收敛 topology_g31 配跑 → 分层插桩（rank 索引干净 → select 层 semantic 分 → 单进程探针 → conftest 守卫真异常 → `_embed_state` 追踪）。
3. **WP3 worker 崩溃（分片 1）**：12-17 转储与 2026-12-19 本波基线轮第二遍转储均为 `Current thread: Garbage-collecting`；后者中断帧是纯 pytest 调用栈（无 pydantic/registry 帧）、落点漂移到 `test_stats_breaks` → **注册期只是巧合落点，真实现场是进程级 GC pass 内段错误**。registry 无 `__del__`/weakref/atexit 钩子，「析构回调触发注册」不可达。加固：capability oracle 的只读调用点共享 registry（18→2 次 init_tools），cap_o02（metadata/descriptor cache 变异）与 cap_o03（持久 register）走 `fresh=True` 独立实例；断言零改动（22 passed）。具体损坏对象/C 扩展未定（缺原生 backtrace/core）；缓解改为 **opt-in** `PYTEST_GC_FREEZE=1`（默认关闭，避免全局冻结掩盖泄漏），仅已知崩溃分片的诊断/验收轮启用。最终分片 1 A/B 两遍结果见六分片表；已排除假设与取证方法见红灯清单 §三。
4. **新披露（不在 12-18 清单内，本波分片收尾清偿）**：`test_platform_capability_thematic_cartography` 确定性红——#2462（674d5514a，Open-5）给 `worldbank_choropleth` 声明 `capabilities=("thematic_cartography",)` 进入平台绑定投影，测试侧冗余清单 `PLATFORM_BINDINGS` 未随动。追加一项（排序末位 + 来源注释）→ 25 passed。
5. **最终分片暴露的其余本波/测试契约残余**：API docs 生成区随 ramp 改名刷新（3 passed）；env 钉扎补 3 个 PI_TURN_CLOSING_*（4 passed）；map intent 同步 D09 完整四键前缀 `domain/count/pi_activation/next_action`（11 passed，排序断言加强）；O12 pin 274→276（#2462 新增 public.observation.materialize + raster.source.weather_radar，22 passed）；grid_binning prefix 补 hexbin_extrusion（29 passed）；quality report 随 manifest 指纹下游再生（五闸 24 passed）；scenario_candidates 断言同步产品 `(created_at, candidate_id)` 稳定序（`-n 2` 13 passed）；delayed heartbeat reclaim 允许同 tick `completed` 中间态（精确负载 6 项 `-n 2` 6 passed ×2）。

## 改动清单（Architecture & Files）

- `migrations/env.py`：+2 行显式模型 import（④）。
- `app/schemas/ramp_editor_schema.py` + `app/api/routes/ramp_editor.py`：`PreviewResponse` → `RampEditorPreviewResponse`（⑥）。
- `tests/cartography/golden/mutation_parity_corpus.golden.json`：重钉（①②）。
- `tests/test_adr_numbering.py`：矩阵进位一行（⑦）。
- `tests/test_runtime_chaos_pi.py`：两处断言同步显式契约（⑧⑨）。
- `tests/conftest.py`：`GIS_TOOL_SURFACE_WARMUP=0` 测试基线、`_embed_state` 持锁复位、3 个 PI_TURN_CLOSING_* 钉扎、opt-in `PYTEST_GC_FREEZE=1`（WP3/WP4，共享 fixture 面为本波所有权）。
- `tests/unit/test_tool_retrieval_v4.py`：autouse `_isolated_embedding_state`（WP4）。
- `tests/unit/gis/test_capability_ecosystem_oracles.py`：`_registry()` 共享缓存 + cap_o02/cap_o03 `fresh=True` 逃生口（WP3）。
- `tests/unit/gis/test_platform_capabilities.py`：`PLATFORM_BINDINGS` 随动一项（新披露）。
- `tests/unit/gis_harness/test_map_intent_next_action.py`：D09 完整四键前缀断言。
- `tests/unit/gis/test_g02_science_oracles.py`：O12 pin 274→276（#2462 两个新算法）。
- `tests/unit/gis/test_gis_lib_registries.py`：grid_binning prefix 补 hexbin_extrusion。
- `tests/unit/scenario_harness/test_scenario_candidates.py`：列表断言同步 `(created_at, candidate_id)` 稳定序。
- `tests/unit/test_geocompute_v6_chaos.py`：delayed heartbeat reclaim 允许同 tick `completed` 中间态（后续终态断言保留）。
- `app/services/gis_harness/expression_constraint.py`、`app/tasks/explorer/task_chain.py`、`app/services/gis_harness/skill_jobs/store.py`、`app/services/series_production/tasks.py`：4 个纯注解收敛（unannotated_defs 1874→1870）。
- `scripts/debt_ratchet_baseline.json`：visual_evaluator 文件迁移路径等值迁移（8→8，无上限上调）。
- 派生物：`docs/api-docs.md`、`docs/quality/QUALITY_MANIFEST.md` + `quality-manifest.json`、`docs/quality/quality-report.json`、`docs/quality/generated-artifacts.json`、`tests/quality/snapshots/{openapi,api_contract_fields}.json`。
- `docs/quality/SHARD_RED_LIST.md`：WP6 重写为 fe917e044 实测版（历史版下沉存档）。
- `planning/GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO/`：BASELINE / PLAN / DECISIONS / DEDUP_MATRIX / LEDGER / REVIEW / PR_BODY。
- **不碰**：P1 工作流/分诊脚本/CHANGELOG/.goal-loop-ledger；#2469/#2470 文件与安全测试（python_exec/runner.py、workflow_runtime driver/store、jobs/store 等）；P4 frontend/e2e；P5 数据访问契约与 PMTiles；P6 vendor pin / scripts/pi_* / model_runtime / strict 工具清单。

## 红灯清单对账表（12-18 版 18 项 + 1 崩溃 → fe917e044）

| # | 项 | 当前状态 |
|---|---|---|
| ①② | mutation_parity golden ×2 | **本波重钉**（74 passed） |
| ③ | subagent role budget | 跨波清偿确认（#2464；28 passed） |
| ④ | alembic env imports | **本波修复**（3 passed） |
| ⑤ | fork merge ts 排序 | 跨波清偿确认（#2464；23 passed） |
| ⑥ | PreviewResponse 短名 | **本波修复**（57 passed） |
| ⑦ | adr section 矩阵 | **本波修复**（9 passed） |
| ⑧⑨ | chaos pi abort 标记 | **本波修复**（16 passed） |
| ⑩ | q3release 前置 | **本波再生成**（五闸 24 passed） |
| 11/12 | q3coord preflight / artifactgraph ledger | **本波再生成**（同根） |
| 13 | cap_o05 golden lexicon（崩溃载体） | 单跑绿（22 passed）+ WP3 加固；分片口径见下 |
| 14-16 | rerank ×3 | **本波根治**（顺序污染 → 夹具免疫；电池 A 2808 passed） |
| 17/18 | geov8 / geov6chaos | 单跑绿（21/9 passed）；分片口径见下 |

## 六分片结果表（fe917e044 + 本波最终 diff；`-n 2`；`PYTHONFAULTHANDLER=1`；分片 1 A/B 显式 `PYTEST_GC_FREEZE=1`）

| 分片 | 结果 | 失败数 | 归属 |
|---|---|---|---|
| 1A（`PYTEST_GC_FREEZE=1`） | **2 failed / 6570 passed / 24 skipped（30:34）**；崩溃特征 0 | 2 | P6 Pi-chat：`test_pi_sse_idempotency` ×2（纯 master 同红） |
| 1B（`PYTEST_GC_FREEZE=1`） | **2 failed / 6570 passed / 24 skipped（30:17）**；崩溃特征 0 | 2 | 同 A：P6 Pi-chat `test_pi_sse_idempotency` ×2 |
| 2 | **1 failed / 8099 passed / 28 skipped（32:29）**；崩溃 0 | 1 | P3 #2469：`test_chaos_v3::test_worker_loss_sweeps_and_allows_retry`（jobs/store cutoff 契约） |
| 3 | **2 failed / 6027 passed / 27 skipped / 5 xfailed（23:14）**；崩溃 0 | 2 | P1/并波 debt_ratchet；P5 capability binding ratchet（20>17） |
| 4（修正后补跑） | **4 failed / 6106 passed / 36 skipped（40:38）**；崩溃 0 | 4 | P1 派生物×2 + P1 认证表 + P6 Pi parity |
| 5 | **4 failed / 6153 passed / 52 skipped / 1 xfailed（22:39）**；崩溃 0 | 4 | P1 determinism 认证表；P6 工具说明护栏×2 + review timeout |
| 6（修正后补跑） | **3 failed / 5531 passed / 35 skipped（28:54）**；崩溃 0 | 3 | P6 Pi-chat：turn state machine + nested no-progress ×2 |
| **合计（7 个最终读数）** | **45056 passed / 18 failed / 226 skipped / 6 xfailed** | **18（去重 16）** | **无归属 = 0** |

## 验证命令与输出摘要（Test Evidence）

```bash
# 修改子集（20 个显式文件 + tests/unit/series_production/ 目录；连续两遍）
.venv/bin/python -m pytest tests/test_model_metadata_registration.py tests/test_adr_numbering.py \
  tests/test_runtime_chaos_pi.py tests/data/test_field_compute_review_v1.py \
  tests/cartography/test_mutation_parity_corpus.py tests/unit/gis/test_capability_ecosystem_oracles.py \
  tests/unit/gis/test_platform_capabilities.py tests/unit/test_tool_retrieval_v4.py \
  tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py \
  tests/test_api_docs_drift.py tests/unit/test_env_hygiene.py \
  tests/unit/gis_harness/test_map_intent_next_action.py tests/unit/gis/test_g02_science_oracles.py \
  tests/unit/gis/test_gis_lib_registries.py tests/unit/test_expression_constraint.py \
  tests/test_explorer_task_chain.py tests/unit/series_production tests/unit/gis_harness/test_skill_job_prepare_v1.py \
  tests/unit/scenario_harness/test_scenario_candidates.py \
  tests/unit/test_geocompute_v6_chaos.py \
  -q --no-cov -p no:cacheprovider -rfE
# 380 passed / 1 skipped ×2

.venv/bin/python -m pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q --no-cov -p no:cacheprovider
# 59 passed

.venv/bin/python -m pytest tests/quality/test_structural_perf_gates.py -q --no-cov -p no:cacheprovider
# 7 passed / 1 skipped

.venv/bin/python -m pytest tests/quality/test_quality_report.py tests/quality/test_quality_manifest_gate.py \
  tests/quality/test_generated_artifact_graph.py \
  tests/integration/test_quality_v3_coordination.py::test_preflight_full_pass_on_master \
  tests/integration/test_quality_v3_release.py::test_no_evidence_is_not_ready_with_explicit_violations \
  -q --no-cov -p no:cacheprovider
# 24 passed

PYTEST_GC_FREEZE=1 .venv/bin/python -m pytest tests/unit/test_pi_bridge_leak.py \
  tests/unit/test_gc_process_recovery_review.py tests/unit/test_tool_surface_warmup.py \
  -n 2 --dist loadfile -q --no-cov -p no:cacheprovider
# 4 / 7 / 7 passed（逐文件）

# 精确负载 6 项（rerank×3 + geov8 + geov6chaos + capability oracle）
.venv/bin/python -m pytest \
  tests/unit/test_tool_retrieval_v4.py::test_rerank_prior_failure_downrank_and_fallback_boost \
  tests/unit/test_tool_retrieval_v4.py::test_rerank_continuation_boost_and_injection \
  tests/unit/test_tool_retrieval_v4.py::test_rerank_deterministic_preference \
  tests/unit/test_geocompute_v8_fabric.py::TestSchedulerReservationAndFallback::test_gpu_fallback_strips_gpu_request \
  tests/unit/test_geocompute_v6_chaos.py::TestKillScheduler::test_delayed_heartbeat_reclaim \
  tests/unit/gis/test_capability_ecosystem_oracles.py::test_cap_o05_golden_lexicon_cases \
  -n 2 --dist loadfile -q --no-cov -p no:cacheprovider -rfE
# 6 passed ×2（delayed heartbeat 中间态断言修正后）

.venv/bin/python scripts/debt_ratchet.py check
# exit 1：dict_str_any 9641>9526、except_silent 359>354、god_modules 2 文件；
# per-file series_production 2>0、jobs/store 8>7、python_exec/runs 1>0（P3 禁触），逐文件归属见红灯清单

uvx --offline ruff check app/ tests/ main.py manage.py
# exit 1：仅 tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001（#2469/P3 禁触）

git diff --name-only -z origin/master -- '*.py' | xargs -0 uvx --offline ruff check
# All checks passed（修改文件零新增 Ruff 问题）
```

## Review 意见与清偿（Independent Review）

独立只读对抗 review 初审：P0×0、P1×2、P2×5、P3×1，均已处理或明确归属：

- **P1 共享 registry 缓存污染** → cap_o02 改用 `fresh=True` 独立实例（与 cap_o03 一致）；文件 22 passed。
- **P1 embedding 预热线程竞态** → 测试基线 `GIS_TOOL_SURFACE_WARMUP=0` 从源头关闭后台预热；`_embed_state` 复位与检索器同锁；topology_g31 + retrieval 配对复跑 48 passed。
- **P2 GC freeze 范围过大** → 改默认关闭、仅 `PYTEST_GC_FREEZE=1` opt-in；GC 敏感测试在显式启用下 4/7 passed，warmup 专项测试通过。
- **P2 map intent 断言弱化** → 改为更强精确前缀 `domain/count/pi_activation/next_action` + `next_action < tools`；11 passed。
- **P2 派生物依赖图缺口** → 修正根因叙述，不再把漂移单独归因于某一提交；artifact_graph 输入声明补齐归 P1 派生工具链后续。
- **P2 debt 披露不完整** → 迁移 visual_evaluator 基线路径、收敛 4 个纯注解（unannotated_defs 1874→1870）；余债逐文件归属 P1/P3/P6。
- **P3 注释键名误写** → `on_demand_activation` 更正为实际产品键 `pi_activation`。
- **二次 review**：P0×0 / P1×1 / P2×1 / P3×1。P1（`routes/series_production.py` 属 #2469 禁触面）已撤回，改在 `skill_jobs/store.py` 与 `series_production/tasks.py` 收敛，unannotated_defs 仍回 1870；P2（WP6 未落地）在最终分片后重写；P3（缺可复跑命令块）在收尾补。
- **最终独立 review**：P0×0 / P1×0 / P3×2，P3 已修（测试文件计数、debt per-file 披露）。末轮 geocompute 时序断言修正复核无 P0/P1：仅把同 tick 的合法 `completed` 中间态纳入允许集合，后续终态 `completed` 断言原样保留。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：app/ 侧改动 = 2 行模型 import + 一次 schema 类改名（FastAPI schema 名变化为**修复性**恢复既有短名；`RampEditorPreviewResponse` 为新名无消费者）+ 4 个纯注解收敛（运行时零语义变化）；测试侧不弱化断言（chaos pi 钉更强载荷；map intent 精确四键前缀强于旧前三键；golden 重钉有契约背书；夹具加固不触断言）。
- 回滚开关：无 flag；可按提交粒度 revert（fix(models) / fix(schemas) / test(redlist) / test(harness) / test(stability) / test(contracts) / chore(debt) / chore(derived) / docs(redlist)）。
- 残余风险（如实披露）：
  ① `debt_ratchet.py check` 在**纯净 fe917e044 即红**：`dict_str_any 9641>9526 (+115)`、`except_silent 359>354 (+5)`、god_modules 两文件超 slack；+115 = b828 实测 9561→当前 9641 的 **+80** 新增，加 12-17 P2 创造的 35 余量被后续并波消耗。本波已迁移 visual_evaluator 基线路径并收敛 4 个纯注解（unannotated_defs 1874→1870 回基线）；剩余 dict/except/god 与 per-file series_production、jobs/store、python_exec/runs 含本波禁触文件，逐文件归属见红灯清单 §四。基线无上限上调。
  ② worker 崩溃根因未定（GC pass 内段错误，原生 backtrace 缺失）：两度转储证明落点漂移、注册期非必要因；本波完成垃圾风暴削减 + opt-in `PYTEST_GC_FREEZE=1` 缓解（默认关闭）。最终分片 1 A/B 两遍（显式启用缓解）结果见六分片表；已排除假设与取证方法披露于红灯清单。
  ③ ruff 全仓 1 error = `tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001`（**#2469 新增文件，P3 占用面**，不越界修；旧 #2457 DTZ001 已被 #2468 重写消除）。

## Out of Scope

- 不合并本 PR、不等线上 CI（仓库纪律）；六分片为本地 `-n 2` 口径（CI 为 `-n auto`，结论以本地为准）。
- 不改各并行波占用面（见改动清单「不碰」）；不上调 debt_ratchet / structural 基线。

---
字段核对清单（docs/dev/pr-body-template.md 自校验）：标题含 type/goal-id ✓；来源可追溯 ✓；根因与证据含 file:line ✓；改动清单新增/修改文件齐全 ✓；验证命令可原样复跑含输出摘要与两遍一致 ✓；Review 意见与清偿 ✓；风险与回滚 ✓；Out of Scope 逐条含归属 ✓
