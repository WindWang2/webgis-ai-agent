# PR: p2: 后端测试套件收敛——六个分片 60+ 既有失败按域清零（数据织物/GIS 注册表、鉴权安全、Pi 运行时/流式、拓扑/执行器、性能基准）+ 分片红灯清单归零

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261206-P2-BACKEND-TEST-SUITE-CONVERGENCE（run 47639740185「Backend Tests (2)–(6)」全部失败测试及其最小产品修复的唯一所有者；WP1–WP5 五工作包）
- Baseline：`origin/master @ c8b93d7b4`（2026-12-06，执行时实测；与任务书快照比对：无漂移）
- Dedup：open PR=0 / open issues=0（2026-12-06 实测）。P1 占 CI/quality/debt-ratchet 面、P3 占 atlas/前端、P4 占 workflow_runtime/migrations、P5 占 model_runtime/tools——本 PR 零触碰（唯一例外 tests/quality/snapshots/openapi.json，派生工件经标准命令再生，见 DEDUP_MATRIX「快照再生气口」）；`app/services/chat/` 零触碰（WP3 修复全部测试侧）。

## 根因与证据（Problem Evidence）

1. **geocompute 复用 0/50**（perf 门 7 红之 2）：`f1a53effb` SEC 加固引入 `cache_owner_isolated`——owner 域 `anonymous` 按设计不入复用库；两基准匿名执行。→ 基准显式 caller。
2. **corpus 冻结表漂移 ×3**（perf 门 7 红之 3）：od 族＝ADR-0092 D7（`0e40829e0`）显式把成本矩阵移出流量链，冻结表标定于设计之前（20/22 行仍吻合，polygon 行+工具类行漂移）；rs-cube 行**在校准提交 `6777ad508` 上复现实证即陈旧**（geojson_fc 从未在链上解析）。→ 按语料 docstring 授权的「显式重新审计」更新，逐行注明来源提交。
3. **KNN 统计族几何门过宽**（corpus 50 例 + spatial-regression/local-autocorr）：`required_geometry=["Polygon","MultiPolygon"]` 与算法描述符（to_utm_gdf+KNN，GEOGRAPHIC_OK）、本体（geometry_expectations 含 point）、冻结表（point 数据走角色级降档）三者矛盾 → 点数据被 reroute 到 point_pattern_quadrat（换统计量）。→ 五族 recipe 几何门清空，降档交还角色资格（实验证 nominal_point 契约逐字节吻合）。
4. **reroute 语义越权**（autocorr missing-field 行）：`science_blocked` 仅源于 `block_method` 义务，其 DSL 语义=保留方法+`tier=blocked`+披露；改选=回答另一个问题。→ reroute 收窄于 `data_blocked:`（既有 reroute 测试只锁 data_blocked，不受影响）。
5. **描述符契约违约簇**（gis_lib_registries/data_contracts_v2/backend_sdk_v3 共 7 例）：survey_sampling `raster_object` 出词表（615cebc8f）、data_fusion_authoring native 无算法（0854e1326 未设 status）、trend_surface `approximate` 缺 `approximate=True`（3772ff2bd）、network 两文献 id 出语料（8f984bf38）、moving_object 复合 unit 串（afc5b922c）、survey uncertainty/conformance 路径笔误——全部修产品 descriptor，validate()==[] 恢复。
6. **指纹基线漂移 ×28**：`49cf1356d` 把 execution 预算三字段纳入 `QuerySpecV2.canonical_dict()` → normalized_query → plan 指纹全表变化；计划语义未变（缺省值显式投影）。→ 按测试内 C1 同口径全表重钉（新值与 CI 报告值逐位互证）。
7. **geoparquet 损坏文件裸抛**（2774fb6bf）：footer 提前打开的 try 只接 ImportError/DataFabricError，ArrowInvalid 裸抛。→ 补 except → SourceBadResponseError（与执行段同样式）。
8. **situation 编译 map_state 重复读 ×3**（4cf8badf3 漏姊妹路径）：scenario 投影未带 `state_hint`。→ 注入复用本轮 map_state（6→2 恢复契约）。
9. **tier-2 域标注不可达 + finalize_display 被预算截断**（audit4）：8 个域标签无关键词映射（20 工具）；#981 字节预算把 #978 SYSTEM_PROMPT 收尾钩子挤到第 90 位丢弃。→ 词表补 7 键（工具 domains 零改动）+ finalize_display 前门级豁免。
10. **鉴权扫描器滞后**（test_api_auth_required 9 例）：26 条路由中 24 条为「optional 依赖+体内所有权 helper」但 helper 名不在词表；vector_pdf 的 pin 被体内 fail-open readiness 块的 verify_session_owner 名字旁路。→ 词表 +11 名（逐一核实转发 verify_session_owner 或 owner-scoped 解析）+ allowlist 2 条（带理由）+ pin 优先收口（走 _export_principal 的路由只认 pinned AST）。**零弱化**：全部条目对应已核实的真守卫。
11. **PreviewResponse 短名消歧破坏**（G17 3657e6fed 引入同名类触发 FastAPI 全局消歧）：→ data_import 侧域前缀化改名 + 快照再生（delta=消歧还原）。
12. **redact_url 不脱敏 query 凭证**（#2233 契约）：userinfo-only 语义漏 `?token=`。→ 值级脱敏（键名/结构保留，凭证词根参数打码）。
13. **Pi 两相协议 mock 滞后**（G22-P1）：streaming/settlement stub 只 mock 单发 request，abort 的 issue/collect 链 `await MagicMock` → TypeError 被清理路径吞掉；settlement 用例 patch 名（bind_turn_prompt）在现链路不可达。→ stub 升级四件套 + patch 名随链路演进修正（契约断言原样保留）。
14. **ring stub / g31 / executor v4**：per-generation stderr ring（f8ce0be6c）stub 未跟 `ring=`；g31 种子用户缺 role（F-SEC-01 gis:write 403）+ `get_event_loop` 在 pytest-asyncio 后失效（asyncio.run 化）；executor v4 复用用例匿名域无缓存（owner_scope_override 隔离域）。
15. **环境型**：mapspec_store::test_validate_and_compile 依赖 frontend jiti（backend 分片不装）→ skipif 门（CI 口径为 skip 非 fail）。A 与 test_api_g31 的 22 例同类修复一并处理。

## 改动清单（Architecture & Files）

- 产品（16 文件）：`app/contracts/print_layout_pages.py`（新增，ADR-0216 kernel 下沉）；`app/lib/cartography/print_layout_schema.py`、`app/services/print_layout_authoring/pages.py`（shim）；`app/lib/gis/capabilities/{survey_sampling,data_access}.py`、`app/lib/gis/algorithms/{survey_sampling,interpolation,moving_object,network}.py`、`app/lib/gis/method_references.py`；`app/services/data_fabric/adapters/geoparquet_adapter.py`、`app/services/data_fabric/security.py`；`app/services/scenario_harness/{store,projection}.py`、`app/services/gis_situation/compiler.py`；`app/services/tool_catalog.py`；`app/services/gis_harness/recipe_packs/statistics.py`、`app/services/gis_harness/plan_candidates.py`；`app/schemas/data_import_schema.py`、`app/api/routes/data_import.py`；`app/evaluation/quality_corpus.py`（冻结表+工具类矩阵，重审计注释）
- 派生工件（3 处，均标准命令再生，delta 纯净）：`tests/quality/snapshots/openapi.json`（PreviewResponse 消歧还原 + 既有陈旧补齐）、`docs/api-docs.md`（同一投影）、`docs/catalog/execution-catalog/{summary,capability-chains,recipes}.md+manifest.json`（描述符/recipe 几何变更投影）、`tests/quality/snapshots/api_contract_fields.json`（改名后 __model__ 刷新）。与 P1 波次的再生气口：openapi.json 与 execution-catalog 4 文件 P1 PR 亦将再生——先后合并方 rebase 后重跑同一生成命令即收敛（DEDUP_MATRIX「快照再生气口」）。
- 测试（17 文件）：optimizer_v5 / issue_2233 / file_adapters_v2（无改）/ composition_template_assets_db / test_gis_situation_compile_diff / test_tool_retrieval_v4 / test_label_authoring_model / test_memory_governance / test_review_core_low_boundaries / test_mapspec_store / test_api_auth_required / test_data_fabric_security_v2 / test_field_compute_review_v1（无改，快照恢复后自绿）/ test_streaming_lifecycle / test_turn_settlement_seam / test_pi_perf / topology_workbench/{test_ruleset_repair_g31,test_api_g31} / test_geocompute_executor_v4 / benchmarks/{test_data_control_plane_v5,test_geobench_v3,test_planner_runtime_perf}；派生快照 `tests/quality/snapshots/openapi.json`（标准命令再生）
- 详见逐文件修复表（Test Evidence 后）。

## 验证命令与输出摘要（Test Evidence）

- 逐文件验收（--no-cov；任务书 Oracle 的每个文件 -q 通过）：
  - WP1 批（15 文件）：**468 passed / 1 skipped**（mapspec jiti 环境型 skip）
  - WP2+WP3 批（9 文件）：**185 passed**
  - 新增断言面连续两遍：**4 passed ×2**
  - ruff：`ruff check app/ tests/ main.py manage.py` → **All checks passed!**（exit 0）
  - 边界：`python scripts/check_import_boundaries.py` → **OK**；`git diff --check` → 干净
- **perf gate 全量（18 文件，CI 同命令）连续两遍（两遍逐案一致）**：
  - 运行 1：**130 passed / 1 failed**（1:53）
  - 运行 2：**130 passed / 1 failed**（1:49）
  - 唯一 failed = `tests/benchmarks/test_quality_scenario_corpus_perf.py::test_quality_corpus_slice_budget[science_]` 的 1 案例残余（hotspot-line；**纯净基线同红**、审定级，见残余风险①）。CI 基线的 perf 门 7 红（run 47639740185 实锤）中 6 红已清零（data_/basemap_ 切片、复用×2、planner memo、ring stub）；corpus 切片失败案例数从 50（data_ 26 + science_ 20 + basemap_ 4）降到 1。
- **六分片连续两遍**（production.yml 同命令；`-n 2` = CI 2 核 runner 实效并行度）：
  | 分片 | 纯净基线 c8b93d7b4 | 本分支 pass1 / pass2（pass3=再生后） |
  |---|---|---|
  | 1 | 75 | 51 / **46** |
  | 2 | 31 | 30 / **30** |
  | 3 | 51 | 37 / **36** |
  | 4 | 38 | 19 / 19 / **18** |
  | 5 | 28 | 14 / 16 / **12** |
  | 6 | 75 | 40 / 40 / **39** |
  | 合计 | **298** | 191 / 187 → **181** |
  - 逐案差集：only-in-baseline 120 例 = 本 PR 修复（+3 例派生工件再生）；only-in-mine 10 例=负载型 flaky（单跑全绿，0 真回归）。任务书枚举的 WP1–WP4 失败清单**全部清零**。
  - 残余 180 例为**基线既有**（raster/GDAL、ogc tiles、外部域棘轮、P1 所有权面 quality 清单、corpus 1 例审定级残余）——逐类证据与归属见 `docs/quality/SHARD_RED_LIST.md` §二。
- ruff：`ruff check app/ tests/ main.py manage.py` → All checks passed!（exit 0）
- 边界：`python scripts/check_import_boundaries.py` → OK
- `git diff --check` → 干净
- 纪律：本地并行度 ≤2（xdist 按分片串行）；`--no-cov`；`-m "not perf and not cartography and not real_services"`；env -u 干净变量；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent（非实现者，实际执行只读验证 + 本地取证）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×5
- 清偿：
  - P1（corpus 行「新引入」指控）：**前提经纯净基线复现证伪**（该分片车道测试在 c8b93d7b4 本红；本 PR 使失败案例数净减少）；证据表述已修正、残余已登记 SHARD_RED_LIST §二.C、实现者签字接受。详见 `REVIEW.md` R1。
  - P2（redact 回写风险/ mapspec 无 CI 覆盖）：契约与覆盖面在 PR body 残余风险如实披露（R2/R3）。
  - P3×4 已当场清偿：compiler 注释缩进、脱敏保留 `=`、kernel 模块登记、corpus 注释块化（R4–R8）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 DB/迁移改动；OpenAPI delta = 消歧还原 + 既有陈旧补齐（`DataImportPreviewResponse` 新名，`PreviewResponse` 短名恢复唯一——对依赖旧长名的外部客户端属恢复性变化）；鉴权面只收口（扫描器精度 + finalize_display 可达性恢复），无路由放行变化。
- 回滚：revert 单 commit 即回基线；无 env 开关依赖。
- 残余风险（如实披露）：① corpus hotspot-significance-geometry_line 1 例为**基线既有**审定级残余（纯净基线复现；需按触发条件求值已声明回退的特性设计，武断实现会翻转 slope/hillshade 等 20+ 冻结行；证据链见 DECISIONS.md#2 / SHARD_RED_LIST §二.C，reviewer R1 签字接受）；② od_flow_edges schema 预算放宽的根治（工具描述符瘦身）在 P5 占用面（app/tools/flow_tools.py），本波以预算 8192 承接；③ redact_url 新增 query 值打码后，若前端把脱敏 URL 原样回写 create/update，`********` 会被当真实凭证入库——connection_registry 既有设计为写路径存 SecretStore 原文、record 存脱敏形（reviewer 核实），本波未新增写入口拒绝逻辑（显式记录契约）；④ mapspec_store→jiti 接线契约当前无 CI lane 覆盖（backend 分片无 frontend deps，skipif 口径如实登记）。

## Out of Scope

- P1-owned 既有红（本 PR 零增量，stash 实证）：test_security_regression、test_ci_perf_coverage_contract×4、test_endpoint_scope_matrix、test_structural_perf_gates×3、test_foundation_v2_infra×2——归属并行 P1 PR（其 worktree 已在改对应面）。
- perf 门 hotspot-line 残余 1 例（审定级）→ 后续专项。
