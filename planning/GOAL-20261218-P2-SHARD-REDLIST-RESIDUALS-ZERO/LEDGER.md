# LEDGER — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

命令口径：`.venv/bin/python -m pytest <file> -q --no-cov -p no:cacheprovider`；原始日志 `/tmp/p2-20261218/`。

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-20261218-p2`（fe917e044）；venv py3.12 + requirements-dev（exit 0）；pnpm frozen（exit 0）；开局三读（PR open=0、issue=0、master 前移至 fe917e044） | — | 环境就绪 | WP1 |
| 1 | 无改动；WP1 十四文件定向复跑（后台串行，`PYTHONFAULTHANDLER=1`） | 14 文件逐项 | ①②④⑥⑦⑧⑨⑩+#11/#12 红；③⑤ 已被 #2464 修复；#13-18 单跑绿；详见 BASELINE §一 | WP2 修复 + WP4 复现 |
| 2 | ④ `migrations/env.py` 补 `approval_countersign`/`ramp_editor` 两行显式 import（ADR-0346，既有行风格） | `pytest tests/test_model_metadata_registration.py` | **3 passed** | ⑦ |
| 3 | ⑦ `tests/test_adr_numbering.py` GLOSSARY_SECTION_ADRS 补 `"Ramp Editor & Approval Countersign": "0346"`（按 docs/adr/0346 标题核验；正则捕获裸 `&`，首版 `&amp;` 已纠） | 同文件 | **9 passed** | ⑧⑨ |
| 4 | ⑧⑨ `tests/test_runtime_chaos_pi.py:134,489` 断言 `result == {}` → `== {"skipped": True, "reason_code": "abort_skip_wrong_session"}`（10d8ebd6b/#2428 显式契约；不弱化，反而钉 reason_code） | 同文件 | **16 passed** | ⑥ |
| 5 | ⑥ `app/schemas/ramp_editor_schema.py` + `app/api/routes/ramp_editor.py`：`PreviewResponse` → `RampEditorPreviewResponse`（1+5 处；契约=既有短名与 $ref 零变化，6431852f9） | （快照再生成后一并验证） | 待 WP2 收尾 | ①② golden |
| 6 | ①② `ZCODE_PARITY_GENERATE=1` 重钉 golden；diff 仅契约声明的三类行（message 详情/correction_hint `(M)`/`code` 键） | 正常模式同文件复跑 | **74 passed**；diff 4+/2- | WP4 复现线 |
| 7 | 无改动（诊断）：电池 B（55 候选文件+retrieval 同进程） | 电池 B | **929 passed / 1 skipped**——B 半区无污染 | 电池 A 二分 |
| 8 | 无改动（诊断）：新披露 `test_platform_capability_thematic_cartography` 确定性红（#2462 674d5514a 加 `worldbank_choropleth` capability，测试冗余清单未随动） | 电池 A 复现 + 单跑同红 | 电池 A：rerank ×3 **精确复现**（形态与 12-17 分片逐位一致）；platform_capabilities 单跑红 | 修 PLATFORM_BINDINGS |
| 9 | `tests/unit/gis/test_platform_capabilities.py` PLATFORM_BINDINGS thematic_cartography 追加 `worldbank_choropleth`（排序末位，附来源注释） | 同文件 | **25 passed** | 二分定位 rerank polluter |
| 10 | 无改动（诊断）：bisA1（1-27）复现 rerank ×3 + manifest gate；bisA2（28-55）**无 rerank 复现** | 二分 R1 | polluter ∈ bisA1 前 27 | 二分 R2（bisB1/bisB2） |
| 11 | 无改动（诊断）：WP3 加固评估——cap_o02 变更带 monkeypatch 撤销、ExtensionHost 只读、cap_o03 唯一持久 register | 读码 + 电池 A 形态比对 | 共享 registry 方案安全 | R2 落点 |
| 12 | ①② `ZCODE_PARITY_GENERATE=1` 重钉验证（见轮 6）+ WP3 fixture 加固：`test_capability_ecosystem_oracles.py` `_registry()` 共享缓存（18→2 次 init_tools）+ `fresh=True` 逃生口给 cap_o03 | 同文件单跑 | **22 passed**（29.5s→17.9s） | 二分 R2 收敛 |
| 13 | 无改动（诊断）：二分 R2——bisB1（13 文件）无 rerank 红（仅 manifest gate 前态）；bisB2（14 文件）rerank ×3 复现 | 二分 R2 | polluter ∈ bisB2 | 二分 R3 |
| 14 | 无改动（诊断）：二分 R3——bisC2（后 7）**绿**；bisC1（前 7）rerank ×3 复现 | 二分 R3 | polluter ∈ 前 7 | 二分 R4 |
| 15 | 无改动（诊断）：二分 R4——bisD1（前 3）**绿**（82 passed）；bisD2（后 4）rerank ×3 复现 | 二分 R4 | polluter ∈ {tools_residual, web_search_434, topology_g31, agent_swarm_delegation} | 二分 R5 |
| 16 | 无改动（诊断）：二分 R5——bisE1（tools_residual+web_search）**绿**（43 passed）；bisE2（topology_g31+agent_swarm）复现 | 二分 R5 | polluter ∈ {topology_g31, agent_swarm} | 二分 R6 一对一 |
| 17 | 新披露红修复（见轮 8-9）复验入账：platform_capabilities 25 passed；已改文件 ruff All checks passed | ruff + 单跑 | 通过 | R6 落点 → 机制诊断插件就绪 |
| 18 | 无改动（诊断）：R6 一对一——agent_swarm 单配**绿**（68 passed）；topology_g31 单配复现 | 二分 R6 | polluter = `tests/topology_workbench/test_api_g31.py`（配跑） | 机制诊断 |
| 19 | 无改动（诊断）：诊断插件 v1-v7 逐层抓现行——`rank` 层索引干净（hits 仅 other_tool）→ `select` 层见 `semantic(score=0.7)` → 单进程探针证明真实模型本机可加载且给 cont_tool 打 0.704 → pytest 内首试模型加载失败被 60s 记忆化（单文件绿的原因）→ 临时还原 `raise ... from None` 抓真异常 | 分层插桩 | 真异常 = `tests/conftest.py:440` fail_fast 守卫（防无界网络） | 定位守卫绕过路径 |
| 20 | 无改动（诊断）：pair 跑 + `_embed_state` 追踪——topology 测试后 model=None，随后 `q='warmup'` 调用加载**真实 SentenceTransformer**：lifespan `run_in_executor` 预热线程（main.py:464）落在模块级 fixture 的 init_tools 窗口（per-test 守卫缺席）→ 真模型驻留进程级缓存 | 追踪 | 机制闭环（TOCTOU） | 还原 TEMP-DIAG + 双夹具加固 |
| 21 | 修复 WP4：①根 conftest `_reset_chat_engine_singletons` 前后各复位 `_embed_state`（harness 所有权）；②victim 文件 `test_tool_retrieval_v4.py` autouse `_isolated_embedding_state` 夹具（12-15 golden_surface 先例同款）；临时诊断补丁已还原（`git diff` 零残留） | 配对复跑 | **48 passed**（原 3 failed） | 电池 A 复验 |
| 22 | ⑥ 收尾：`API_SNAPSHOT_UPDATE=1` 再生成快照（90/90 行，短名在场/长名清零/新名 3 处） | fieldcompute+api_compat | **57 passed** | 电池 A 复验 |
| 23 | 电池 A（55 文件+retrieval）修复后复跑 | 全电池 | **2808 passed / 1 failed**（仅 manifest gate，随后轮 24 修复） | 派生物再生成 |
| 24 | ⑩/#11/#12 收尾：`gen_quality_manifest.py` + `check_generated_staleness.py --update` | 四闸定向（manifest gate/artifactgraph/q3coord preflight/q3release） | **20 passed** | WP8 |
| 25 | WP8：`debt_ratchet.py check`（exit 1，**纯净 master 即红**）+ 结构性能门 | 两闸 | 结构门 **7 passed/1 skipped**（基线零改动）；棘轮 +115 dict_str_any 等归 12-17 夜间并波与 #2462/#2469（含本波禁触文件），逐文件归属入红灯清单 | WP7 |
| 26 | WP7：九个修改文件合并回归（第二遍证据） | 合并跑 | **229 passed** | WP5 分片马拉松启动（1,1,2,3,4,5,6） |
| 27 | 无改动（观测）：分片 1 第一遍 | 马拉松 | **4 failed / 6568 passed / 33:04，崩溃特征 0**；首遍日志被同文件名第二遍覆盖（脚本缺陷，失败集身份从第二遍取） | 分片 1 第二遍 |
| 28 | 无改动（观测+分诊）：分片 1 第二遍 **5 failed（含 1 崩溃牺牲者）**——崩溃 = GC pass 段错误（faulthandler：`Current thread: Garbage-collecting`，中断帧纯 pytest，**无 pydantic/registry 帧**）落点 `thematic_authoring/test_stats_breaks`；12-17 的「注册期」系巧合落点，实为进程级 GC 遍历段错误族（出现率 ~1/6500 用例·遍） | 转储比对 | 崩溃口径未达标（第二遍有崩溃）→ gc.freeze 缓解计划 | 另 4 失败单跑分诊 |
| 29 | 修复：`test_response_field_signatures_unchanged`——字段契约闸钉响应模型身份，ramp 改名致 2 端点 `__model__` 变化；`API_CONTRACT_FIELDS_UPDATE=1` 刷新（diff 恰 2 行） | 同文件 ×2 | **1 passed**（首遍 skip=refresh） | sse 幂等分诊 |
| 30 | 分诊：`test_pi_sse_idempotency` ×2 单跑同红；**纯 master 检出（fe917e044）同红** → 并波带入的 master 级确定性红（chat turn 终态事件缺失，产品面 Pi/chat 域）→ 本波归属披露不越界修 | 纯 master 对照 | 2 failed（与分片一致） | O12 预算分诊（马拉松后） |
| 31 | 无改动（观测）：六分片马拉松全部完成——1×2 / 2 / 3 / 4 / 5 / 6；失败并集 24（含 1 崩溃牺牲者）；shard4 另有 coverage 子进程 GC 段错误 1 error | junitxml + 日志 | 结果表见 PR_BODY / 红灯清单 | 残余单文件分诊 |
| 32 | 修复：`docs/api-docs.md` 随 OpenAPI ramp 改名再生（diff 恰 2 行：data-preparation 短名恢复 / ramp 新类名） | test_api_docs_drift ×2 | **3 passed** | env hygiene |
| 33 | 修复：`tests/conftest.py` `_ENV_BASELINE` 补 3 个 PI_TURN_CLOSING_* 钉扎（ADR-0349，与 .env.example 默认等价） | test_env_hygiene | **4 passed** | map intent |
| 34 | 修复：map intent 断言由「前三键精确集合」同步为 D09 的完整前缀 `domain/count/pi_activation/next_action`，并保留 next_action 先于 tools listing（强化原 envelope 顺序契约） | 同文件 | **11 passed** | O12 pin |
| 35 | 修复：O12 pin 274→276（#2462 Open-3/Open-4 新增 public.observation.materialize + raster.source.weather_radar，集合差逐一核对） | 同文件 | **22 passed** | grid_binning |
| 36 | 修复：grid_binning legacy prefix 补 hexbin_extrusion（#2462 Open-4 新 provider，legacy 两项相对序不变） | 同文件 -n 2 | **29 passed** | capability ratchet 归属 |
| 37 | 分诊：capability ratchet 17→20 的新增 3 行 = dataset_materialization 的 materialize_dataset / materialize_remote_raster_asset / read_coverage_subset（b828 对照集合差）→ P5 数据访问契约占用面，归属不越界修 | b828/current 报告 diff | 归属 P5 | WP3 崩溃缓解 |
| 38 | WP3 缓解：`pytest_collection_finish` 在 xdist worker 且显式 `PYTEST_GC_FREEZE=1` 时 `gc.collect(); gc.freeze()`——两度转储均为 GC pass 内段错误且落点漂移，冻结 import 期对象图以缩小 C 扩展 tp_traverse 遍历面；默认关闭，不关闭 GC、不改断言/产品语义 | GC 敏感 -n 2（opt-in） | pi_bridge_leak **4 passed**；gc_process_recovery **7 passed**；structural gate **7 passed/1 skipped** | 最终六分片 |
| 39 | 修复：`quality_report` 纯 master 绿、本波红 = manifest 刷新直接下游；按依赖序 `gen_quality_manifest → gen_quality_report → staleness --update` 再生 | 五闸定向 | **24 passed** | 最终六分片 |
| 40 | 分诊：foundation_v2_infra / cancellation_resource_certification / determinism_certification 在**纯 master 同红** → P1/并波派生物归属；tool_description_guardrail 单文件绿、分片红 = specialist 角色注册把 spawn description 632→762（P6 面）→ 归属 P6 | 纯 master 对照 + 角色探针 | 归属披露 | 最终验收 |
| 41 | 独立对抗 review：P0×0 / P1×2 / P2×5 / P3×1。P1-1 共享 registry 的 descriptor cache 污染 → cap_o02 改 `fresh=True`；P1-2 预热线程竞态 → 基线 `GIS_TOOL_SURFACE_WARMUP=0` + `_embed_state` 持锁复位 | capability 22 passed；topology+retrieval 配对 **48 passed** | P1 清零 | P2 修正 |
| 42 | P2 GC freeze 范围过大 → 改 opt-in `PYTEST_GC_FREEZE=1`（默认关闭）；map intent 断言弱化 → 精确四键前缀 `domain/count/pi_activation/next_action` + next_action<tools | opt-in GC：leak 4 / recovery 7 / warmup 7 passed；map intent 11 passed | P2 修正 | debt 收敛 |
| 43 | P2 debt 披露不完整 → baseline 路径迁移 visual_evaluator.py→visual_evaluator/__init__.py（8→8）；expression_constraint/task_chain/skill_jobs.store/series_production.tasks 4 个纯注解收敛（二次 review 后撤回 #2469 禁触的 routes/series_production 改动） | unannotated_defs **1874→1870（回基线）**；dict_str_any 9641（零净增）；相关测试 12/18/20 passed | 非禁触可收敛项清零；余债归属 | 派生链刷新 |
| 44 | P2 派生物依赖图叙述修正：不再把漂移单独归因于 #2469 测试文件；artifact_graph 输入声明缺口归 P1 后续。P3 注释键名 on_demand_activation→pi_activation | 文档/计划同步 | review 意见全部处理或归属 | 最终六分片 |
| 45 | 二次 review：P0×0/P1×1/P2×1/P3×1。P1 = routes/series_production.py 属 #2469 禁触面 → 撤回两处注解，改 skill_jobs/store.__init__ 与 series_production/tasks._run_async 等价收敛 | unannotated_defs 仍 **1870**；dict_str_any 仍 **9641**；替代文件测试 **9/20 passed**；禁触文件 diff 为空 | P1 清零 | 最终六分片 |
| 46 | 最终派生链刷新 + 修改子集两遍（含 skill_job_prepare） | 五闸 **24 passed**；修改子集 **358 passed / 1 skipped ×2** | 通过 | 启动 final3 六分片（1A/1B opt-in freeze + 2–6） |
| 47 | 无改动（最终实测）：分片 1 A（`PYTEST_GC_FREEZE=1`） | **2 failed / 6570 passed / 24 skipped（30:34）**；崩溃特征 **0**；失败仅 `test_pi_sse_idempotency` ×2（P6/纯 master 同红） | 崩溃口径 A 遍通过 | 分片 1 B |
| 48 | 无改动（最终实测）：分片 1 B（`PYTEST_GC_FREEZE=1`） | **2 failed / 6570 passed / 24 skipped（30:17）**；崩溃特征 **0**；失败集与 A 完全一致 | **A/B 连续两遍无 worker 崩溃，口径达成** | 分片 2–6 |
| 49 | 无改动（最终实测）：分片 2 | **1 failed / 8099 passed / 28 skipped（32:29）**；崩溃 **0**；失败 = `test_chaos_v3::test_worker_loss_sweeps_and_allows_retry`（P3 #2469 jobs/store cutoff） | 归属 P3 | 分片 3 |
| 50 | 无改动（最终实测）：分片 3 | **2 failed / 6027 passed / 27 skipped / 5 xfailed（23:14）**；崩溃 **0**；失败 = debt_ratchet（P1/并波）+ capability binding ratchet 20>17（P5） | 归属 P1/P5 | 分片 4 |
| 51 | 无改动（最终实测）：分片 4 | **5 failed / 6106 passed / 35 skipped（40:50）**；崩溃 **0**；失败 = foundation_v2_infra×2 + cancellation certification（P1）+ pi_stream parity（P6）+ 新披露 scenario_candidates 顺序稳定失败 | 4 项归属；新增项待单跑分诊 | 分片 5 |
| 52 | 无改动（最终实测）：分片 5 | **4 failed / 6153 passed / 52 skipped / 1 xfailed（22:39）**；崩溃 **0**；失败 = determinism certification（P1）+ tool description guardrail×2 + review settle timeout（P6） | 归属 P1/P6 | 分片 6 |
| 53 | 无改动（最终实测）：分片 6 | **3 failed / 5531 passed / 35 skipped（30:52）**；崩溃 **0**；失败 = Pi turn state machine + nested no-progress×2（P6） | 归属 P6；六分片完成 | 修 scenario_candidates 新披露 + 补跑分片 4 |
| 54 | 修复新披露 scenario_candidates：断言同步产品 `(created_at, candidate_id)` 稳定序（旧断言只按 ID，负载下误红） | `-n 2` 文件 **13 passed**；auth/import/结构门 **66 passed/1 skipped**；最终修改子集 **371 passed/1 skipped ×2** | 通过 | 分片 4 补跑 |
| 55 | 无改动（最终实测）：分片 4 修正后补跑 | **4 failed / 6106 passed / 36 skipped（40:38）**；崩溃 **0**；scenario_candidates 已消失，失败 = P1 派生物×2 + P1 认证表 + P6 Pi parity | 通过；最终七遍合计 45056 passed / 18 failed / 226 skipped / 6 xfailed，去重 16 项全归属 | WP6 红灯清单重写 |
| 56 | 精确负载 6 项 `-n 2` 连续两遍：第一遍 6 passed，第二遍 1 failed（`test_delayed_heartbeat_reclaim` 中间态断言只允许 queued/leased/running）；诊断复现同红 | 根因 = `coord.tick()` 负载下可同 tick 完成，`completed` 是合法中间读数；后续 `_wait_terminal_ticked == completed` 守卫原样保留 | 修正允许集合含 completed；精确 6 项连续两遍 **6 passed ×2** | 分片 6 补跑 |
| 57 | 无改动（最终实测）：分片 6 修正后补跑 | **3 failed / 5531 passed / 35 skipped（28:54）**；崩溃 **0**；失败 = Pi turn state machine + nested no-progress×2（P6），与修正前一致 | 最终读数回填；七个最终读数合计仍为 45056 passed / 18 failed / 226 skipped / 6 xfailed，去重 16 项全归属 | 最终修改子集连续两遍 |
| 58 | 最终修改子集（20 个显式文件 + `tests/unit/series_production/` 目录，含 geocompute）连续两遍 | **380 passed / 1 skipped ×2**（123.01s / 121.49s） | WP7 最终代码态两遍一致 | 最终闸门复核 + 提交 |
| 59 | 最终态质量五闸 / 结构门 / debt / Ruff / 边界复核 | 五闸 **24 passed**；结构门 **7 passed / 1 skipped**；debt 仍为纯净 master 已有 9641>9526、359>354 与 P3/P6 余债；修改文件 Ruff 全通过、全仓仅 #2469 禁触文件 1 个 DTZ001；禁触文件重叠 **0** | 无本波新增棘轮/鉴权/所有权放宽 | 提交 + push/PR |
| 60 | 最终提交 `b0f1883e7` 后尝试 push / PR | `git fetch` 与 `git push -u origin` 均 TLS `unexpected eof`；SSH 22/443 均 `Connection closed` | 本地分支已提交且工作树干净；**PR 未创建（外部网络阻断）**，未合并、未等待 CI | 网络恢复后 push 并用 `PR_BODY.md` 创建 PR |
| 61 | 网络恢复后收尾：切至可用 Clash 节点，fetch 确认 `origin/master` 仍为 `fe917e044`，push + 创建 PR | push 成功；PR **#2477 OPEN**（base `master`，非 draft）；工作树干净 | 本地验证口径无需 rebase；未合并、未等待线上 CI | 结束 |
