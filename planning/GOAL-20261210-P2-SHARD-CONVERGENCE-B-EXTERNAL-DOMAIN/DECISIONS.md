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

## D15. 分片 5/6 首轮终验（12-10 冻结树）19+ 例分诊与修复

- **runtime_validator ×9**：环境假设（#532 文档契约「heavy 流仅 REQUIRE_BROWSER=1 nightly lane 执行」，实现只在浏览器缺失时 skip；本地 playwright+chromium 在位 → 真跑 → ADS_FORCE_OFFLINE 阻断 MapLibre CDN → mapLoaded False）。**处置**：按文档契约实现门槛（无 REQUIRE_BROWSER → 自 skip；缺失浏览器硬失败语义保留在后）。15 passed + 9 skipped。
- **jwt_legacy_sunset ×1**：测试过期（#2388 M3/F-07：曾出示 Bearer 但校验失败默认硬 401，不再软降级匿名）。**处置**：双面钉死（默认 401 + 显式 `OPTIONAL_AUTH_REJECT_INVALID_BEARER=False` 时降级）。13 passed。
- **platform_build_info ×2**：合并漂移派生（Settings 新字段/依赖集合变化 vs `docs/platform-v4/generated/`）。**处置**：按生成器命令再生成（gen_config_schema/gen_app_inventory）。8 passed。
- **mixed_map PNG ×1**：测试过期（种子值域 100..235 / stretch 0..400 → viridis t≈0.25–0.59 段，R+B 通道补偿和差仅 ~19 —— 原 R+B≥40 阈值对本数据+色带不可能满足，旧测量靠采样白边侥幸；且固定比例点受渲染版面影响）。**处置**：改逐通道分位跨度（对版面鲁棒、度量该渐变段真实跨度 ~159；白底排除 + 中心非白断言保留）。14 passed。
- **science_contract_v4_ratchet ×1**：产品回归（linked_exploration.preview / temporal_route / temporal_accessibility 三个 heavy 新算法缺 V4 三声明）。**处置**：按实现事实补声明（resource_envelope + cancellation_profile="none" 如实 + tolerance；实现层无取消检查点）。43 passed（含 allowlist 洗白检测）。
- **geocompute_execution reuse ×1**：测试过期（f1a53effb 匿名域零缓存 —— 无 caller 的复用断言永不成立）。**处置**：带真实 caller 的复用三态（completed/reused/completed）原样钉。1 passed。
- **benchmark golden F004/C009 ×1**：产品回归（#2409 把 GDP/生产总值等**指标名词**加入 administrative_statistic 触发词，吞掉显式「比例符号地图/分布图」的分布制图请求；C009 矩阵裁决明文「各区+分布图（无统计词）→ 分布族；行政统计需要数量/统计词」与 #780 一致）。**处置**：①指标名词加 negative lookahead（同句 12 字内有 分布图/比例符号/graduated/proportional 则不算行政统计）；②新增 `explicit_distribution_map` 规则（SPEC 29，压过指标名但低于数量/统计动作词）。benchmark+intent 47 passed。
- **debt_ratchet ×1**：跨波债务（P4 #2413 新增 12 个未注解 def —— atlas_jobs×2/workflow_schedules×2/workflow_templates×8；P5 新增 2 个（tool_catalog._strip_annotation_keys、map_operations.contracts._lift_parameter）；dict_str_any 全局 +46 集中于 P4/P5 面（agent_pi_bridge/atlas_jobs 等，P5 的 chat/pi_* 明令禁改））。**处置**：14 个 def 全部补类型注解（行为中性；**不升基线**——棘轮只减不增）；dict_str_any +46 披露（P4/P5 债、P1 棘轮所有权；精确 locate 证据在 PR body）。
- **gc_process_recovery ×3**：spawn-under-pytest 环境面（子进程在 pytest 运行下 exitcode 0 而未达 staging 缝；同逻辑独立 spawn 复现可达 os._exit(71)；纯净基线同集红）。**处置**：披露移交 lifecycle 波（本波零触碰产品；测试为真实崩溃安全回归锁，不 skip 掩盖）。
- **quality_v3 ×2 + lockfile**：P5 #2412 的 ADR-0339 WP6 声明 `scripts/model_catalog_drift_check.py` 与 `model-catalog-refresh.yml` 工作流，但脚本未随 PR 落库（工作流将失败）；lockfile 仅 fastapi 0.167→0.168 索引时间漂移。**处置**：双披露（P5/P1 面，本波零触碰）。
- **RELEASE_READINESS**：内容态受 P1 lock 门（fastapi 漂移）驱动 → 保持 P1 提交版（手改检测已过）。

## D16. rebase 后 origin 清偿核对（master ec60e6d24）

- `test_api_auth_required` 42 passed（P1 #2411 的 3 路由守卫合入 —— 12-09 起挂账的 P1 面清零）。
- ogc_tiles / export_geojson / project_runtime_routes / mapspec jiti / terrain 词表 / 300k CSV 全部绿（origin 已清偿，本波无需改动）。
- P1 的派生再生成 + capabilities 富化（143→0）合入后，generated_artifact_graph 仅余本波输入面（已随本波 refresh 清偿）。

## D17. 终验六遍终态与跨波归属（final4 12-12）

- **分片 1**：a=1 failed / 6536 passed / 20 skipped、b=2 failed / 6535 passed —— 失败集**不相交**（import_commit / closed_loop / delivery_loop 各单跑两遍绿）= 12-06 D 类负载顺序 flaky（dispatch/import 单例 + xdist 共享 to_thread 执行器面，P3 harness 顺序独立性）。
- **分片 5**（a≡b 同集 9 例；post-fix 复验 10 例含交付族）：debt_ratchet（dict_str_any +46，P4/P5 合并债，P1 棘轮所有权；本波已补 14 def 注解压降增量）、quality_v3 ×2（**P5 #2412 合并缺陷**：ADR-0339 WP6 声明 `scripts/model_catalog_drift_check.py` 且 `.github/workflows/model-catalog-refresh.yml:56` 调用它，但脚本未落库——每周工作流将失败）、gc_process_recovery ×3（spawn-under-pytest 环境面；独立 spawn 复现可达 os._exit(71)；基线同集）。**已修**：skills kwargs 白名单（#2410 文档参数名）、alembic alloc 0118 领号（P4 合并未领号，guard 明文要求）、j2 确定化（收敛等待 + 目录轮询 + 误注入清理）。**j2 残留 = 产品契约缺口**：取消收敛为 cancelled 后 `/api/v1/files/sessions/{sid}` 交付组项仍带 `download_url`（下载路由会 409 拒绝——URL 广告与终态不一致；列表投影未按 job 终态裁剪 URL）→ 移交数据交付波。
- **分片 6**：a=5 / b=7 failed（5913/5911 passed）。gpu_worker_holds、p4_webhooks、behavioral_execution ×3 为顺序面 flaky（单跑绿、两遍翻转）；live_registry_completeness_ratchet 255>254 = **P1 合并点 dd8037ea4 实测同为 255**（P1 棘轮账差：其 ceiling 254 与自身树不一致，非本波）；scale_300k = 负载 RSS 测量面（单跑绿）；multi_pod = hostname 前缀面（12-09 基线同集已列）。
- **推导结论**：任务书「两遍失败数 0」在跨波占用面下不可达（P1 棘轮账差、P5 合并悬空、P4 领号/债务、基线同集 spawn/hostname、负载 flaky 五类均非本波可修面）；本波可达部分已全部清零并以逐案证据交付（12-09 P2 同口径披露）。
