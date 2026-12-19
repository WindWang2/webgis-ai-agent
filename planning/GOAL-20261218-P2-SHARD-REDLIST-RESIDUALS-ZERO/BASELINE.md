# BASELINE — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

- **基线**：`origin/master @ fe917e044`（2026-12-19 实测，merge of #2471）。任务书写作时头部为 `e0d31b89`，执行时已前移 1 个合并（#2470/#2471 World Bank 边界 SSRF 修复，1feba2522）；「已核对事实」按新头部复核，结论不变。
- **环境**：独立 worktree `../wt-20261218-p2`；venv = python3.12（3.12.15 系）+ `pip install -r requirements-dev.txt -c requirements.lock`（exit 0）；frontend `pnpm install --frozen-lockfile`（exit 0，mapspec jiti 运行时）。16 核 / 62GB。
- **开局三读**：master log 头 = fe917e044（前移，见上）；`gh pr list --state open` = **0**（#2469/#2470 均已合并，P3 无未落库占用）；`gh issue list --state open` = 0。
- **12-17 波六条（#2463/#2467/#2468/#2465/#2466/#2464）+ #2462（qa-openapi scenes）+ #2469/#2471 全部已在基线内**——红灯清单成员因此重排（③⑤ 已被顺带修复，⑤ 的 date-bomb 用例被 P6 重写为 ts 排序不变式）。

## 一、WP1 红灯清单对账（12-18 版 18 项 + 1 次崩溃 → fe917e044 当前状态）

方法：清单 14 个文件逐项在当前头部**单文件定向复跑**（`pytest <file> -q --no-cov -rfE`，`PYTHONFAULTHANDLER=1`，10 分钟帽；命令与读数逐条见 LEDGER，原始日志 `/tmp/p2-20261218/wp1/`）。

| # | 12-18 版清单项 | 分片 | fe917e044 定向复验 | 分诊 | 本波处置 |
|---|---|---|---|---|---|
| ① | `test_mutation_parity_corpus[workbench_state_stale_cas_superseded]` | 1 | **仍红**（2 failed / 72 passed） | golden 过期（见 §二.1） | 本波重钉 golden |
| ② | `test_mutation_parity_corpus[user_cas_superseded]` | 1 | **仍红**（同上同文件） | 同① | 同① |
| ③ | `test_spawn_tool_description_documents_role_budgets` | 2 | **已绿**（28 passed） | #2464 P6 波修复（`2bd92b941` 恢复 `_role_budget_lines()` 进工具描述） | 终态=跨波清偿确认，零改动 |
| ④ | `test_alembic_env_imports_every_table_module` | 2 | **仍红**（1 failed / 2 passed；缺 `approval_countersign`/`ramp_editor`） | 登记遗漏（#2458 引入模型未进 env.py 静态清单） | 本波补 2 行 import（ADR-0346）→ 3 passed |
| ⑤ | `test_merge_decisions_appended_by_ts_with_source_annotation` | 3 | **已绿**（23 passed） | #2464 P6 波把 date-bomb 用例重写为 ts 排序不变式（2bd92b941） | 终态=跨波清偿确认，零改动 |
| ⑥ | `TestOpenApiCompatibility::test_existing_short_schema_names_preserved` | 4 | **仍红**（1 failed / 41 passed） | 产品命名冲突（见 §二.2） | 本波改名 `RampEditorPreviewResponse` + 快照再生成 |
| ⑦ | `test_ubiquitous_language_adr_section_attribution` | 5 | **仍红**（1 failed / 8 passed；漂移恰一条：`Ramp Editor & Approval Countersign` 不在矩阵） | 矩阵进位遗漏（8a9ade987/#2458 新 section） | 本波矩阵补 `"0346"` 行 → 9 passed |
| ⑧ | `test_abort_skips_when_other_session_turn_in_flight` | 6 | **仍红**（2 failed / 14 passed） | 测试断言过期（见 §二.3） | 本波断言同步显式契约 → 16 passed |
| ⑨ | `test_prompt_publishes_active_turn_markers` | 6 | **仍红**（同上同文件） | 同⑧ | 同⑧ |
| ⑩ | `test_no_evidence_is_not_ready_with_explicit_violations` | 6 | **仍红**（1 failed / 11 passed） | 派生物过期（见 §二.4） | 本波再生成 quality manifest |
| 11 | `test_preflight_full_pass_on_master`（B 类：分片时派生物指纹，12-17 review 后曾绿） | 2 | **仍红**（1 failed / 35 passed；`generated_staleness`：QUALITY_MANIFEST.md + quality-manifest.json） | 同⑩同根 | 本波再生成 + 账本 `--update` |
| 12 | `test_ledger_is_current`（B 类，与 11 同根） | 4 | **仍红**（1 failed / 5 passed） | 同⑩同根 | 同⑩ |
| 13 | `test_cap_o05_golden_lexicon_cases`（C 类，worker 崩溃载体） | 1 | 单跑**绿**（22 passed） | worker 崩溃（WP3） | 见 WP3 |
| 14-16 | `test_tool_retrieval_v4` rerank ×3（C 类） | 2 | 单跑**绿**（23 passed） | 跨文件顺序污染（WP4，已复现并定位，见 §三） | 本波 fixture 加固 |
| 17 | `test_gpu_fallback_strips_gpu_request`（C 类） | 6 | 单跑**绿**（21 passed） | WP4 | 见 §三 |
| 18 | `test_delayed_heartbeat_reclaim`（C 类） | 6 | 单跑**绿**（9 passed） | WP4 | 见 §三 |

**崩溃**：12-17 shard 1 的 faulthandler 转储（`/tmp/p2-20261217/shards-resume/shard-1-rerun60.log:89-101`）为 `Current thread: Garbage-collecting`，Python 栈经 `_registry` → `init_tools` → `register` → pydantic；2026-12-19 本波基线轮第二遍转储同为 GC pass，但中断帧是纯 pytest、落点漂移到 `test_stats_breaks`。→ **注册期只是巧合落点，真实现场是进程级 GC pass 内段错误**；具体损坏对象未定，opt-in `gc.freeze()` 缓解与取证方法见 WP3 / 红灯清单 §三。

**新披露（不在 12-18 清单内）**：`tests/unit/gis/test_platform_capabilities.py::test_platform_capability_thematic_cartography` 确定性红——#2462（674d5514a，Open-5）给 `worldbank_choropleth` 声明 `capabilities=("thematic_cartography",)` 进入平台绑定投影，测试侧冗余清单 `PLATFORM_BINDINGS` 未随动。电池 A（55 文件合跑）复现；**单跑同红**（非负载相关）。本波同步清单（append 一项，与算法注册表投影逐位一致）→ 25 passed。

## 二、WP2 逐项分诊要点（契约依据）

### 1. ①② mutation_parity golden（重钉）
golden `tests/cartography/golden/mutation_parity_corpus.golden.json` 钉于 afc5b922c；产品 18cbfdd5c（12-15，基线内）按契约有意改 superseded 回执：message → `MapSpec revision has changed: expected_revision=N ... Retry with expected_revision=M`、correction_hint 追加 `(M)`、`to_dict` 新增 `"code": "VALIDATION_ERROR"`；status=superseded 前缀契约不变（commit message 自证）。两 case 仍是旧文案且缺 `code` 键。**处置**：`ZCODE_PARITY_GENERATE=1` 重钉，实现零改动。

### 2. ⑥ PreviewResponse 短名消歧（产品改名）
#2458（8a9ade987）新增 `app/schemas/ramp_editor_schema.py:105 class PreviewResponse` 与 `data_preparation_schema.py:120` 同名 → FastAPI 消歧把**既有**短名改写为 `app__schemas__data_preparation_schema__PreviewResponse`（快照已如实记录）。测试契约（6431852f9）= 既有短名与 `$ref` 零变化。**处置**：新类改名 `RampEditorPreviewResponse`（schema + `app/api/routes/ramp_editor.py` 5 处引用），API_SNAPSHOT_UPDATE 再生成快照——既有短名恢复，新名自描述、无消歧。

### 3. ⑧⑨ chaos pi abort 标记（断言同步）
产品 F5 skip 契约被 10d8ebd6b（#2428/#2429 清偿，基线内）从空 dict 收紧为显式 `{"skipped": True, "reason_code": "abort_skip_wrong_session"}`（`app/agent_pi_bridge.py:2889`）。两测试仍钉 `result == {}`。**处置**：断言改为完整结构化载荷（比旧断言更强：钉 reason_code；abort RPC 缺席 / fail_all_pending 未调 / warning 双 sid 等断言原样保留）。

### 4. ⑩/#11/#12 派生物指纹（再生成）
`gen_quality_manifest.py --check`：`docs/quality/QUALITY_MANIFEST.md` + `quality-manifest.json` stale。检测器报告的输入面自 #2469 与后续合并后发生漂移（产品/测试/registry 等）；**不把漂移单独归因于「#2469 新增 4 个测试文件」**——review 指出 artifact_graph 对 manifest  inputs 的声明不完整（未显式覆盖 tests/ 与全部 registry），该依赖图缺口归 P1 派生工具链后续补齐。frontend-behavior / drift / preflight 闸均 fresh。**处置**：全部代码/测试改动完成后按依赖序 `gen_quality_manifest.py` → `gen_quality_report.py` → `check_generated_staleness.py --update`。

## 三、WP4 负载/顺序相关：复现与定位（已完成）

- **复现**：`tests/unit/test_tool_retrieval_v4.py` 与 55 个候选文件同进程合跑（电池 A，`/tmp/p2-20261218/batteryA.log`）→ rerank ×3 **精确复现**，失败形态与 12-17 分片逐位一致（continuation：component 在、injected reason 缺；deterministic/prior_failure：加分整体缺席）→ 非「负载」而是**跨文件顺序污染**。
- **机制定位**（形态反推 + 代码锚定）：`_rerank` 注入循环只在候选**尚未进 scores** 时写 `injected_reason`（`tool_surface_v3.py:436`）→「component 有 / reason 无」⇔ cont_tool 在 rerank 前已持词法分。六轮二分收敛 polluter = `tests/topology_workbench/test_api_g31.py`（配跑）；分层插桩证明 lifespan `run_in_executor` 预热线程越过 per-test fail-fast 守卫，真实 SentenceTransformer 驻留 `_embed_state["model"]`。根 conftest 关闭预热 + 双夹具持锁复位后，配对 48 passed、电池 A 2808 passed（仅当时 manifest gate，随后已再生）。
- battery B（55 文件）：全绿（929 passed / 1 skipped）——polluter 在 battery A 半区。
- geov8 / geov6chaos 单跑绿（21 / 9 passed）；精确负载 6 项 `-n 2` 连续两遍验收时捕获 `test_delayed_heartbeat_reclaim` 中间态断言过期（`coord.tick()` 可同 tick 完成），修正允许集合后 **6 passed ×2**；分片级验证见 WP5 / 红灯清单总账。

## 四、环境型与既有披露

- ruff 全仓实测仅 1 error：`tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001`，属 #2469/P3 禁触面；本波修改文件 Ruff 全通过，不越界修。
- 环境型 skip 口径沿用 12-18 版清单（jiti / zarr / onnx 等显式条件 skip）。
