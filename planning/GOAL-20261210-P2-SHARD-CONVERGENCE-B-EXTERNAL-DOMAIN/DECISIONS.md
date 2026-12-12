# DECISIONS — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

逐例分诊记录。分类 ∈ {测试过期, 产品回归, 环境假设, 基线需重钉}。基线 = origin/master `6c8d87af5`（任务书钉 `19c9039c5`，origin 已前移；#2408/#2409/6c8d87a 与 WP 域交集仅 WP7.1，本地复跑确认 terrain 词表面已被 origin 清偿）。

## D1. WP1 `tests/unit/test_raster_runtime_v3.py` ×8（calc.tif 产物面）

- **分类**：测试过期（#2132 参数短哈希命名演进 + 仓库目录直写）+ 1 例断言过期（#2133 NaN 缺省）。
- **证据**：`raster_math._suffix_output_path` 带 params 短哈希（`nd_{digest}_calc.tif`）；测试清理/断言仍用旧名 `pa.replace(".tif","_calc.tif")` → FileNotFoundError（分片 (2) CI run 48480080108 同根）。产物落 `data/tmp_v3_tests/`（仓库目录）。
- **契约**：#2132（同输入不同参数不原子覆盖，输出名由输入+参数共同决定）；#2391 G-M3（lib 输入必须在 DATA_DIR/cwd 相对 ./data 内）；12-09 D10 WP8.1 先例（以工具自返 output_path 为权威）。
- **处置**：① autouse 夹具 `monkeypatch.chdir(tmp_path)` —— 模块级 TD 相对路径解析进沙箱，#2391 校验与 tmp_path 承载同时满足，仓库 `data/` 零写入；② 全部 `_calc.tif` 字面引用改为 `r["output_path"]` 权威或 `_calc_outputs(td)` 全域扫描（负例断言同时覆盖哈希命名 → 强度提升）；③ `test_adversarial_divide_zero_no_inf` 断言升 #2133 口径（`not isinf + isnan.all`，原 `isfinite or 全0` 钉的是 nodata=0 旧表示，0 是合法值不能作缺失标记）。

## D2. WP1 `tests/unit/test_fabric_arrow_lane.py` ×6

- **分类**：测试过期（Section 44 本地读根 fail-closed 后夹具未钉根）。
- **证据**：conftest 预占 `DATA_FABRIC_LOCAL_FILE_ROOTS=""`；`resolve_safe_local_path` 空根拒绝（`local file access requires nonempty allowed roots`）；同域 adapter 测试（test_r1_data_p3_20261113 / test_ads_local_adapters）早已 monkeypatch 根到 tmp_path。
- **契约**：data_fabric Section 44 守卫（根内放行/根外拒绝，空根 fail-closed）。
- **处置**：`parquet_source` 夹具钉 `settings.DATA_FABRIC_LOCAL_FILE_ROOTS = str(tmp_path)`。真实守卫语义零改动；非弱化（守卫行为原样在测试路径上执行）。

## D3. WP2 `tests/unit/test_tier_guardrail_678.py` ×3（棘轮）

- **分类**：产品元数据回归（三个 8-21 审计后合入的波次各加 1 个 tier-1 未补偿，40→43；12-06 红名单早记为「早前波次遗留」）。
- **证据**：审计 commit 40889b92a/3b4d70d92（8-21）后 tier-1 增量恰好 3：webgis_user_decision（af7a752a7，11-13 G29）、webgis_visual_evidence_read（eed3fec55，11-15 G36）、inspect_dataset_readiness（b8f8dc8cf，12-02）；棘轮上限 40 只减不增（任务书明文禁止上调）。
- **契约**：#678「新增工具默认 tier=2，tier-1 需要论证」；#715/#979 前门豁免属预算面非 tier 面；tier-2 可达性由域关键词 + list_available_tools（tier-1 恒在）自救通道保证。
- **处置**：三个后审计增量全部降 tier-2（恢复审计定钉 40 集）：inspect_dataset_readiness（+domains=["dataset"]，数据域巡检投影；readiness 结论仍由面板直出）、webgis_visual_evidence_read（domains=["cartography"] 既有）、webgis_user_decision（domains=["mapspec","dataset"] 既有）。G29 交互协议/路由/工作台（pi_* 面）零改动。**不动 DOMAIN_KEYWORDS**（P1 占 test_structural_perf_gates 结构基线，关键词表变更会移其输入）。dataset 可达性测试随动：dataset 域已从 #678 时代 9 工具扩至 120+，#981 字节预算按 webgis_ 前门优先填充 —— 早期 6 核心接入工具不再保证进首轮投影（显式点名仍可达），断言改为注册表元数据钉整域交集 + 原 6 核心工具仍在注册表（产品面未删除）。tier-1 43→40（棘轮只减不增）。

## D4. WP2 `tests/unit/spatial_events/test_invalidation_e2e.py` ×3

- **分类**：测试过期（c7d1feee8 12-03 起包解析按 (owner_scope, project_id) 项目域过滤，夹具包行无 project_id）。
- **证据**：`PackageRegistry.resolve` 新增 `WorkflowPackageRow.project_id == (project_id or "")` 过滤；`_instance_dag` 传实例 project_id；夹具 `WorkflowPackageRow` 未设 → 结构性 PACKAGE_MISSING（失效桥 no-op）。
- **处置**：两处夹具包行补 `project_id` 与实例同域（"proj-1"/"proj-many"）。失效桥真实语义（种子+后代 STALE）照常被断言。

## D5. WP3 `tests/unit/test_project_data_refresh_routes.py` ×6

- **分类**：测试过期（#2388 M6 声明式 scope 矩阵：data-refresh 编排面声明 projects:write；夹具 role=viewer）。
- **处置**：12-09 D10 先例（export/be_audit/lifecycle 夹具升 editor；F-06 role 以 DB 实时值为准）——token claim 与 DB User 行**都**升 editor。权限负例保留：未认证（401/403）+ 跨 owner 404（升级后非空转，真正命中 ownership 检查，拒绝面更强）。

## D6. WP3 `tests/data/test_ingest_seam_v4.py` ×5

- **分类**：测试过期（#2156 P3 fail-closed：无 runtime context 一律 NO_SESSION；测试直调工具未绑已验证上下文）。
- **契约**：#2156 P3（LLM 提供的 session_id 不可信；生产 dispatch 链路总绑定 context）；12-09 D6/WP5.2 先例（bind_runtime_context 绑定值与调用一致）。
- **处置**：5 例包 `bind_runtime_context(session_id=sid)`（test_upload_tools 同款）；负例 `test_no_session_honestly_fails` 原样保留（无上下文 → NO_SESSION 语义钉死）。

## D7. WP4 `tests/unit/extensions_platform/test_worker_integration.py` ×2 —— **产品回归**

- **分类**：**产品回归**（d8c855a94 12-07 Debt Ratchet 机械改写把 `kill()` 的 `proc.wait(timeout=5)` 整行替换成 debug 日志——try 体只剩 logger.debug；SIGKILL 后不回收，调用方紧接着的 `proc.poll()` 非确定性 None，「违规即杀」后置条件失确定性）。
- **证据**：`git log -L` 显示 d8c855a94 把 `proc.wait(timeout=5)` 行替换为 `logger.debug(...)`（bare-pass 清理波次误伤）；两例测试断言 poll() 非 None 失败。
- **处置**：恢复 `proc.wait(timeout=5)`（保留 ratchet 的日志意图）。越权核对：app/extensions_platform/** 不在 P1/P3/P4/P5 占用面。

## D8. WP5 `tests/test_issue543_tool_session_ownership.py` ×6

- **分类**：测试过期（同 D6：#2156 fail-closed 后 `_load_assets`/manage/list 资产工具以 `_resolve_session_id` 起手，无验证上下文返回空）。
- **处置**：6 失败例 + 1 空转例（cross_session_returns_empty 此前因上下文缺失返回空 = 空转通过）包 `bind_runtime_context`（绑定值=调用值；同文件 `test_list_assets_null_upload_time_does_not_crash` 先例）。绑定后跨会话空断言真正命中 SQL 会话过滤（强度提升）；manage/list 的拒绝语义断言原样；鉴权与所有权零弱化。

## D9. WP6 `tests/unit/test_pi_extension_hardening.py::test_before_agent_start_prefixes_unknown_opening`

- **分类**：测试过期（usage_recorder（vendor <1.8.0 能力探测）装载期 stderr 有界诊断与断言行序耦合）。
- **证据**：`usage_recorder.mjs` 契约「旧 vendor 上只打一行有界 stderr 诊断，宿主可结构化识别」；测试 mock pi 无 appendUsage → 诊断行先于 prompt 写入，`splitlines()[0]` 命中诊断。
- **契约**：ADR-0288/0305（身份必须领起 + 原 preamble 保留——产品行为正确，`index.mjs` **零改动**）。
- **处置**：断言改从落盘文件读改写后 prompt（fs.writeFileSync → tmp_path），不与诊断行耦合；断言强度不变（领起 + 保留两断言原样）。

## D10. geocompute 组

- **`test_geocompute_authz.py::test_same_fingerprint_different_owners_recompute`**：测试过期（f1a53effb 11-13 关闭 #2063/#2045 P3 泄漏：共享字面量 anonymous 跨租户命中同一缓存行 → `cache_owner_isolated` 使匿名域不读不写缓存）。匿名断言从 `run_anon2 == "reused"` 进位为 `== "completed"`（隔离意图保留、以更强「零缓存参与」口径钉死）；owner 域隔离三断言原样。
- **`test_geocompute_v7_cluster.py::TestAdminSurface` ×3**：测试过期（c3a9cad47 11-14：`_reject_org_scoped_cluster_admin` 拒绝组织管理员读全局集群控制面；夹具把 admin 也给了 org_id=1）。`_auth` 参数化 org_id；平台管理员 org_id=None；**新增组织管理员 403 负例 ×3**（workers/stuck-reset/metrics，把 c3a9cad47 的拒绝语义从隐式变为钉死）。
- **`test_geocompute_v6_chaos.py::TestKillScheduler::test_delayed_heartbeat_reclaim`**：负载序 flaky（单跑绿、批内红；测试自身为有界轮询无紧 sleep）——分片验收以 CI 命令本地两遍为准，若两遍同红再升层分诊。

## D11. WP4 `tests/unit/test_env_hygiene.py::test_conftest_pins_every_env_example_key`

- **分类**：产品元数据债（.env.example 4 键未在 conftest setdefault 预占）。
- **处置**：conftest 补钉与 Settings 默认等价的安全值：`DATA_FABRIC_GLOBAL_OWNER_VISIBILITY=auto`（development/test 保留 legacy 可见性，语义零变化）、`SESSION_MODEL_CATALOG_EXTRA=""`、`SESSION_MODEL_TOKEN_CAP_MAX=0`、`SESSION_MODEL_TOKEN_CAP_DEFAULT=0`（G37：0=不启用预算控制）。

## D12. 任务书枚举面已被 origin 清偿（基线前移核对结论）

- `ogc_tiles`×5、`project_runtime_routes`×6、`project_data_refresh_merge/diff`、`export_geojson`×4、`test_mapspec_store::test_validate_and_compile`（jiti 探测 —— 本地 pnpm install 后 21 passed 无 skip；production.yml Backend Tests lane 已含「Install Frontend Dependencies (MapSpec CLI runtime)」，无 CI lane 缺口）、`tests/unit/lib/test_terrain_measurements.py`（6c8d87a ft_us 词表修复清偿，25 passed）、`tests/data_operations/test_scale.py::test_scale_300k_csv_bounded_memory_honest_counts`（22s 过、RSS 有界，12-09 基线红已被 origin 清偿）。

## D13. P1 协调披露（本波不动）

- `tests/test_api_auth_required.py::test_mutating_routes_use_auth_enforcing_depends` 红：3 个无鉴权路由（`atlas_jobs.py:create_atlas_template`/`delete_atlas_template`、`session_model_views.py:import_session_endpoint`）**任务书明文归 P1**（「鉴权回归修复（atlas_jobs.py / session_model_views.py 的 3 个路由）」P1 占用面）。本 PR 零触碰；rebase origin/master 后复跑（P1 合入即自愈），PR body 交 P1 协调确认。

## D14. WP8 分片 1 中间态 15 failed 逐例分诊（纯净基线 6c8d87af5 对照：14 例同集红 + 1 例负载 flaky）

- **adr_numbering ×2**：产品元数据回归（#2405 波新落库 ADR-0336/0337 首行 `# 0336.` 不符守卫）。**处置**：补写标准标题（`# ADR-0336：`，正文零改动；12-09 D3 同款，编号守卫明文欢迎补写）+ ubiquitous_language 白名单进位 `('Atlas Workbench v4 / Workflow Runtime v4','0336')`（12-09 D2 同款，标题补写后核验进位）。9 passed。
- **buffer_unit ×2**：测试过期（c087f94c0 12-02 把 BufferAnalysisArgs.unit 词表扩为 `^(m|km|ft|ft_us)$` + 6c8d87a 补齐 ft_us 折算——原断言钉 ft 非法旧词表）。**处置**：真非法单位探针（`furlong`）保持拒绝语义 + ft/ft_us 正面契约断言新增（词表演进两面都钉）。6 passed。
- **science_temporal ×2**：**产品回归**（9518b0fbe 12-05 ADR-0325 WP2 机械注解把 (T,H,W) cloud_mask 误注解为扁平 OptNumListArg——实现层 contract 是 `temporal_cube.from_optical_stack` 的 (T,H,W) 0/1 掩码，NumArrayArg 文档自述即「T×H×W 立方」；注解后工具对真实云掩码永久 VALIDATION_ERROR）。**处置**：三处 `cloud_mask` 注解 OptNumListArg→OptNumArrayArg（恢复实现层契约）。6 passed；strict-tool-manifest 再生成无漂移（不编码 arg 级 items schema）。
- **bivariate_reliability ×1**：产品疏漏（6c32260d7 11-15 `_bounded_receipt` 的 estimate 白名单遗漏 `legend_spec`——预览回执无法承载 paint 预览所需图例，UI/测试均不可核对 paint↔图例同源；提交态估计含同一 dict 且有界）。**处置**：白名单补 `legend_spec`（测试按原断言通过，零断言弱化）。bivariate 全目录 78 passed。
- **tool_catalog ×2**：测试过期（#713/#715 时代 mapspec/statistics 域小；现 mapspec 域 60+ tier-2 候选 > #981 22.5KB 字节预算 ≈ 只装 24 个，首字母序挤掉具名工具）。**处置**：与 D3 同款三重/四重钉（域激活 ≥1 + 注册表在场 + 显式点名必达 + 前门 tier-1 必达），显式点名实测可达（query_terms ASCII 命中排最前）。19 passed。
- **pi_vendor gitlink ×1**：环境假设（vendor/pi submodule 未 init——worktree add 不带 submodule；CI Backend lane `submodules: recursive` 在位）。**处置**：显式 skipif（`vendor/pi/package.json` 不在 = 树未检出；gitlink 元数据断言照跑）。23 passed + 2 skipped（skip 理由自述）。
- **execution_catalog reconcile ×1**：产品回归（注册表实测 685 工具 > 图索引预算 MAX_INDEX_TOOLS=640——字母序截断把尾段 45 工具（webgis_scenario_* 等 G05 面）整体排除出图，catalog↔graph 第三条腿对账全数报 missing，V8 候选规划面永久不可见）。**处置**：MAX_INDEX_TOOLS 640→768（+45 节点，远低于 MAX_NODES 余量；注释引用 685 现实）。20 passed + 图邻接 47 passed。
- **generated_artifact_graph ×1**：**P1 占用面披露**（quality manifest 族 8 文件 stale——12-06 红名单 B 类明文「manifest 再生成属 P1 的派生文件波次」；纯净基线即红）。本波零触碰，rebase 后由 P1 再生清偿；本波 product 输入变化面（execution-catalog docs）已随本波再生成。
- **test_capability_map_covers_plan_capabilities ×1**：负载序 flaky（单跑绿；基线对照亦绿）——pass-b/终验观察。
- **派生物再生成 ×2**：`python -m app.lib.gis.execution_catalog_docs`（本波 tier/注解/图预算输入变化）+ `python -m app.lib.cartography.export_component_catalog`（12-03 合并漂移的孤儿产物——非 quality manifest 族，非任何占用面；差异为 2 个 hillshade 告警码，additive）。drift/parity 测试 7 passed。
