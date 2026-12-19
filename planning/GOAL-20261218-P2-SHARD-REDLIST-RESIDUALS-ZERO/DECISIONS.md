# DECISIONS — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

## D1 ③⑤ 不重复修复：跨波清偿确认
#2464（P6，2bd92b941）已修复 `test_spawn_tool_description_documents_role_budgets`（`_role_budget_lines()` 回接工具描述）并重写 fork-merge date-bomb 用例为 ts 排序不变式。当前头部两文件定向 28/23 passed。本波零改动，红灯清单记「跨波清偿确认」。

## D2 ④ env.py 静态登记补齐（登记遗漏，非运行时缺陷）
env.py 已有 `pkgutil.walk_packages` 运行时兜底，但测试契约是**静态 AST 显式清单**（保证 `git grep` 可读的注册面 + autogenerate 安全）。补 2 行显式 import（ADR-0346，#2458 引入模型），跟随既有行风格。

## D3 ⑦ 术语表矩阵进位（同 12-12 波先例）
8a9ade987（#2458）新增术语表 section `Ramp Editor & Approval Countersign (ADR-0346)`；按 docs/adr/0346 标题核验（色带编辑器 + 审批会签/委派）后在 GLOSSARY_SECTION_ADRS 追进位行。注意正则捕获裸 `&`（首版 `&amp;` 系转写误读，已纠）。

## D4 ⑧⑨ chaos pi 断言同步（产品契约收紧的测试滞后）
产品 10d8ebd6b（#2428/#2429，基线内）把 F5 skip 从空 dict 收紧为显式 `{"skipped": True, "reason_code": "abort_skip_wrong_session"}`（agent_pi_bridge.py:2889）。两测试钉旧空 dict。断言改为完整载荷——**更强**（钉 reason_code），其余断言（abort RPC 缺席、fail_all_pending 未调、warning 双 sid、prompt 发布 `_active_turn_sid`）原样保留。

## D5 ①② golden 重钉（golden 过期，产品契约变更在案）
18cbfdd5c（12-15，基线内）按契约改 superseded 回执：message 带明示 expected/current revision + Retry 指引、correction_hint 追加 `(M)`、`to_dict` 新增 `"code": "VALIDATION_ERROR"`；status=superseded 前缀不变。golden（afc5b922c 钉）落后。`ZCODE_PARITY_GENERATE=1` 重钉；diff 恰为上述三类行（4+/2-），实现零改动。

## D6 ⑥ PreviewResponse 改名（产品命名冲突回归）
#2458 新增 `ramp_editor_schema.PreviewResponse` 与 `data_preparation_schema.PreviewResponse` 同名 → FastAPI 消歧把**既有**短名改写为全限定长名（快照如实记录）。测试契约（6431852f9）= 既有短名与 `$ref` 零变化。新类改名 `RampEditorPreviewResponse`（schema 1 处 + routes 5 处），既有短名恢复；API_SNAPSHOT_UPDATE=1 再生成快照。改名语义自描述、无消歧需求，优先于改测试（契约保护的是 data-preparation 面既有消费者）。

## D7 ⑩/#11/#12 派生物再生成（收尾统一执行）
- 检测器 = `gen_quality_manifest.py --check` 与 `check_generated_staleness.py`；输入面包含产品/测试/registry 等，自 #2469 与后续合并后发生漂移。**不再把漂移单独归因于「#2469 新增 4 个测试文件」**——review 指出 artifact_graph 对 manifest  inputs 的声明不完整（未显式覆盖 tests/ 与全部 registry），该依赖图缺口归 P1 派生工具链后续补齐；本波只按检测器如实再生。
- **次序**：全部代码/测试改动完成后 `gen_quality_manifest.py` → `gen_quality_report.py`（report 聚合 manifest 指纹）→ `check_generated_staleness.py --update`；⑥ 的 OpenAPI 快照与 API 文档单独刷新。五闸定向 24 passed。

## D8 WP4 rerank ×3：跨文件顺序污染（非负载），复现与二分
- 复现：55 文件同进程电池 A 精确复现，电池 B 全绿；六轮二分收敛至 `tests/topology_workbench/test_api_g31.py` 配跑。
- 最终机制：lifespan `run_in_executor` 预热线程与 per-test fail-fast 守卫存在 TOCTOU，真实 SentenceTransformer 在夹具间隙加载并驻留进程级 `_embed_state["model"]`；合成 registry 查询因此拿到真实语义分（cont_tool 0.704、aaa_tool 4.99 > zzz_tool 4.63），rerank 精确序断言翻转。单文件绿 = 首试被守卫拦下 + 60s 记忆化。
- 修复：根 conftest 基线钉 `GIS_TOOL_SURFACE_WARMUP=0` 从源头关闭后台预热；`_embed_state` 复位与检索器同锁；victim 文件 autouse 免疫夹具（12-15 golden_surface 先例）。断言零改动。验证：配对 48 passed；电池 A 2808 passed（仅剩当时未刷新的 manifest gate）。

## D9 新披露：platform_capabilities 绑定清单随动（确定性红）
#2462（674d5514a，Open-5）`worldbank_choropleth` 声明 `capabilities=("thematic_cartography",)` 进平台绑定投影；测试侧冗余清单 PLATFORM_BINDINGS 未随动（单跑同红，非负载相关）。追加一项（排序末位）+ 来源注释。

## D10 WP3 worker 崩溃：现场重读 + 机制修正 + fixture 垃圾风暴削减
- 转储重读（shard-1-rerun60.log:89-101）：`Current thread: Garbage-collecting` 的 Python 栈是**中断现场**而非调用链——线程在 `_registry()` → `init_tools` → `register` → pydantic `model_json_schema` 执行中触发 gen0 GC，段错误发生在 GC pass 内部。registry 全文无 `__del__`/weakref/atexit 钩子，「析构回调触发注册」不可达（grep 验证）。
- 放大因子（本文件独有）：`_registry()` 18 个调用点各自 `init_tools`（数百动态模型/次）。加固：只读调用点共享同一实例（18→2 份垃圾风暴）；cap_o02（改 metadata + descriptor cache）与 cap_o03（持久 register）均保留 `fresh=True` 独立实例，避免缓存污染。断言零改动；文件定向 22 passed，耗时 29.5s→17.9s。
- 第二度转储（本波基线轮 shard-1 第二遍）同为 `Garbage-collecting`，但中断帧是纯 pytest 栈、落点漂移到 `test_stats_breaks` → 注册期只是巧合落点，实为进程级 GC pass 段错误。
- 根因披露口径：具体损坏对象 / C 扩展未定（原生 backtrace/core 缺失）；缓解改为 **opt-in** `PYTEST_GC_FREEZE=1`（默认关闭，避免全局冻结掩盖泄漏），在已知崩溃分片的诊断/验收轮启用。不以重跑掩盖——WP5 分片 1 连续两遍无崩溃为验收口径，未复现即如实披露「崩溃未复现 + 假设排除清单」。

## D11 分片命令与节流
分片命令照 `.github/workflows/production.yml`：`backend_test_shards.py --shard N` 清单 + `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE "@targets"`；本地 `-n 2` 口径沿用 12-17 波；`PYTHONFAULTHANDLER=1`；单分片 60 分钟帽；分片全量仅在 WP5 收尾执行，分片 1 另加第二遍验证无崩溃口径；分片 4/6 在测试契约修正后补跑，总账采用补跑读数。

## D12 WP4 rerank ×3 根因：预热线程 × fail-fast 守卫的 TOCTOU（非负载、非产品回归）
- **失败形态**（12-17 分片 = 本波电池 A 逐位一致）：continuation 用例 component 在 / injected reason 缺；deterministic/prior_failure 分量缺席。
- **定位路径**：55 文件同进程电池复现（battery A red / battery B green）→ 六轮二分收敛至 `tests/topology_workbench/test_api_g31.py` 配跑 → 分层插桩（rank 层索引干净 → select 层见 `semantic(score=0.7)` → 单进程探针证明本机真实模型可加载且给合成词打 0.704）→ 临时还原 `from None` 抓到真异常 = `tests/conftest.py:440` 的 `_offline_embedding_model` fail-fast 守卫 → `_embed_state` 追踪确认配跑中真模型经 `q='warmup'` 加载驻留。
- **根因链**：lifespan 以 `run_in_executor` 预热 `warm_embedding_retriever`（`app/main.py:464`）；预热线程实际执行时机不受控；守卫是 **per-test monkeypatch**（函数级 autouse），线程若落在夹具间隙（模块级 registry fixture 的 init_tools 窗口等），真实 SentenceTransformer 从本地缓存加载（<1s）并**永久驻留进程级 `_embed_state["model"]`**；此后任何文件的合成 registry 检索拿到真实语义分，rerank 精确序断言翻转。单文件绿 = 进程内首试即被守卫拦下 + 60s 记忆化（文件全程 <60s）。
- **修复（只改测试夹具，断言零改动；harness/共享 fixture 为本波所有权面）**：① 根 conftest 基线钉 `GIS_TOOL_SURFACE_WARMUP=0` 从源头关闭后台预热；② `_reset_chat_engine_singletons` 与 victim 文件 autouse `_isolated_embedding_state` 均持 `_embedding_state_lock` 复位 `_embed_state`（12-15 golden_surface 先例）。验证：配对 48 passed；电池 A 2808 passed（仅剩当时未刷新的 manifest gate）。
- **诊断手段留痕**：`/tmp/p2-20261218/diag_plugin.py`（已还原产品侧临时补丁，`git diff app/services/chat/semantic_retrieval.py` 零残留）。

## D13 WP8 debt_ratchet：纯净 master 即红；已收敛非禁触项，余债逐文件归属
- `debt_ratchet.py check` @ 纯净 `fe917e044` **exit 1**：`dict_str_any 9641>9526 (+115)`、`except_silent 359>354 (+5)`、`unannotated_defs 1874>1870 (+4)`、`god_modules` 两文件超 slack（agent_pi_bridge 5164→5228、pi_agent_harness 2212→2305）。
- **+115 的组成**：b828 纯实测 `dict_str_any=9561`，当前 9641，故后续合并新增 **+80**；另 +35 是 12-17 P2 波把 9561→9526 创造的余量被后续并波消耗。不能把 +115 全说成「后续合并新增」。
- **当前 AST/regex 计数（非 delta）**：decision_log_index 27、expression_constraint 22、eval_evidence 15、visual_evaluator/rules 10、goal_verification/l5 9、python_exec/to_workflow 8、visual_evaluator/__init__ 7、python_exec/notebook 5、tool_catalog 4、eval_evidence_schema 3；其余零星。归 #2464/#2466/#2468/#2462 等合并面；其中 decision_log_index/pi_native_surface/tool_catalog/pi_agent_harness 属 Pi 相关、python_exec/jobs-store 属 #2469 家族，均在本波禁触边界。
- **本波实际收敛（只减不增）**：① 基线路径迁移 `app/lib/harness/visual_evaluator.py:8` → `app/lib/harness/visual_evaluator/__init__.py:8`（消除假新增）；② expression_constraint._numeric_entries、task_chain._run_async、skill_jobs/store.PreparedStore.__init__、series_production/tasks._run_async 补纯注解 → `unannotated_defs` 总量 **1874→1870（回基线）**。剩余 per-file `series_production.py 2>0`、`jobs/store.py 8>7`、`python_exec/runs.py 1>0` 均属 P3 禁触面（二次 review 已撤回 routes/series_production 的越界注解）。
- **仍红项**：`dict_str_any +115`、`except_silent +5`（decision_log_index +3 / pi_native_surface +1 / python_exec +3）、god_modules 两文件——全部含禁触文件，不能代改；`test_debt_ratchet` 按 WP6 口径归属上述合并波。基线 JSON 除路径迁移外零改动、无上限上调。
- 结构性能门：`test_structural_perf_gates.py` **7 passed / 1 skipped**，`structural_baselines.json` 零改动。
