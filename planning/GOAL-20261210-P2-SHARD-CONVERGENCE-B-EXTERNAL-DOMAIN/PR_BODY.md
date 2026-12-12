# PR: p2(GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN): 分片收敛 B——外部域本地红 + 分片 5/6 所有权面按域清零

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN 任务书（P2 基础完善波，分片收敛 B = WP1–WP9 外部域 + 分片 5/6 所有权面；前置 GOAL-20261209-P2-SHARD-CONVERGENCE-A 已合入 #2407）。
- Baseline：`origin/master @ 6c8d87af5`（2026-12-10）。任务书钉 `19c9039c5`，执行时 origin 已前移（#2408/#2409 + 6c8d87a）；按协议重新核对：与 WP 域交集仅 WP7.1（terrain 词表），本地复跑确认该面已被 origin 清偿（`tests/unit/lib/test_terrain_measurements.py` 25 passed），分片成员因 round-robin 漂移以当前清单为准。
- Dedup：open PR 仅 #2410（用户本地 cartography 分支，零交集）、open issue 0；P1 占派生文件/lock/atlas_jobs+session_model_views 鉴权修复/quality 门/CHANGELOG（本波零触碰）；P3 占分片 4 负载型 flaky 与 SHARD_RED_LIST（本波零触碰）；P4 占 atlas/workflow 新功能、P5 占 chat/model_runtime/pi_*/index.mjs（本波对 index.mjs 零改动）。**不新增 ADR**（任务书明令；ADR-0338/0339 空闲未动）。

## 根因与证据（Problem Evidence）

1. **calc.tif 产物面（分片 (2) CI run 48480080108 实测 FileNotFoundError）**：`app/lib/geo_analysis/raster_math.py:108` `_suffix_output_path` 自 #2132 起给计算产物加参数短哈希（`<stem>_<digest>_calc.tif`），而 `tests/unit/test_raster_runtime_v3.py` 的清理/断言仍用旧名 `pa.replace(".tif","_calc.tif")`；产物并落仓库 `data/tmp_v3_tests/`（#2391 G-M3 校验要求 DATA_DIR 内，测试用仓库相对目录承载）。
2. **fabric_arrow_lane×6**：conftest 预占 `DATA_FABRIC_LOCAL_FILE_ROOTS=""`（fail-closed），`app/services/data_fabric/security.py:724` 空根拒绝 —— 夹具未钉根（同域 test_r1/test_ads 早已钉 tmp_path）。
3. **tier_guardrail 棘轮 43>40**：8-21 审计（40889b92a/3b4d70d92）后三个波次各加 1 个 tier-1 未补偿（webgis_user_decision af7a752a7、webgis_visual_evidence_read eed3fec55、inspect_dataset_readiness b8f8dc8cf）；12-06 红名单早记「早前波次遗留」。
4. **worker kill() 产品回归**：`app/extensions_platform/worker/client.py:896` kill() 的第二 `try:` 体被 d8c855a94（12-07 Debt Ratchet 机械改写）把 `proc.wait(timeout=5)` 整行替换成 debug 日志（`git log -L` 铁证）—— SIGKILL 后不回收，「违规即杀」后置条件失确定性（#2071 回归锁实测）。
5. **失效桥 no-op**：c7d1feee8（12-03）起 `PackageRegistry.resolve` 按 (owner_scope, project_id) 项目域过滤，`tests/unit/spatial_events/test_invalidation_e2e.py` 包行夹具无 project_id → 结构性 PACKAGE_MISSING。
6. **其余**：#2388 M6 scope 矩阵（refresh routes 需 projects:write，夹具 viewer）、#2156 P3 fail-closed（ingest/issue543 工具直调无已验证上下文）、c3a9cad47（11-14 全局集群面拒绝组织管理员）、f1a53effb（11-13 匿名域零缓存参与）、usage_recorder stderr 诊断与 pi_extension 断言行序耦合、conftest 缺 4 个 .env.example 键钉扎。

## 改动清单（Architecture & Files）

产品侧（6 文件，均为回归修复/疏漏修复）：
- `app/tools/science_temporal_tools.py`：三处 `cloud_mask` 注解 `OptNumListArg`→`OptNumArrayArg`（9518b0fbe ADR-0325 机械注解误把 (T,H,W) 云掩码压成扁平列表——工具对真实掩码永久 VALIDATION_ERROR；NumArrayArg 文档自述即「T×H×W 立方」）。
- `app/services/bivariate_reliability_authoring/service.py`：预览回执 estimate 白名单补 `legend_spec`（6c32260d7 遗漏——预览无法核对 paint↔图例同源；有界面 dict，无要素载荷）。
- `app/services/gis_harness/capability_graph.py`：`MAX_INDEX_TOOLS` 640→768（注册表实测 685 工具 > 预算——字母序截断把尾段 45 工具（webgis_scenario_* 等）整体排除出图，catalog↔graph 对账（execution_catalog 第三条腿）全数报 missing，V8 候选规划面永久不可见）。
- `app/extensions_platform/worker/client.py`：kill() 恢复 `proc.wait(timeout=5)`（d8c855a94 Debt Ratchet 机械改写误删）。

- `app/tools/{semantic_tools,user_decision_tools,visual_context_tools}.py`：三个后审计 tier-1 增量降 tier-2（棘轮 43→40 只减不增），domains 标注保证域关键词可达（dataset/mapspec/cartography/report/statistics 均在 DOMAIN_KEYWORDS 键集）；**不动 DOMAIN_KEYWORDS**（P1 占结构基线）；G29 交互协议/路由/工作台（pi_* 面）零改动，PR body 向 G29/G36 所有者（P5）同步。

测试侧（12 文件，全部附契约依据，详见 DECISIONS.md D1–D13）：
- `tests/unit/test_raster_runtime_v3.py`：autouse `chdir(tmp_path)` 沙箱夹具（仓库 `data/` 零写入）+ calc 产物以工具自返 `output_path` 为权威 + `_calc_outputs(td)` 全域扫描负例（覆盖哈希命名，强度提升）+ divide_zero 断言升 #2133 NaN 口径。
- `tests/unit/test_fabric_arrow_lane.py`：parquet_source 夹具钉 `DATA_FABRIC_LOCAL_FILE_ROOTS=tmp_path`（同域 adapter 测试同款）。
- `tests/unit/test_tier_guardrail_678.py`：dataset 可达性断言随动（域扩容 9→120+ 后 #981 预算按 webgis_ 前门优先填充；改为注册表元数据钉整域交集 + 原 6 核心工具仍在注册表；原 6 样本集钉的是域扩容前旧形状）。
- `tests/unit/spatial_events/test_invalidation_e2e.py`：两处包行补 project_id 同域。
- `tests/unit/test_project_data_refresh_routes.py`：token claim 与 DB User 行双升 editor（#2388 矩阵；12-09 先例）；跨 owner 404 负例保留（升级后真正命中 ownership，拒绝面更强）。
- `tests/data/test_ingest_seam_v4.py`、`tests/test_issue543_tool_session_ownership.py`：bind_runtime_context（绑定值=调用值，#2156 P3；12-09 D6/WP5.2 同款）；issue543 含 1 空转例强化；拒绝语义断言原样。
- `tests/unit/test_pi_extension_hardening.py`：断言改落盘读 prompt（与 usage_recorder 诊断行解耦；领起+保留两断言强度不变；index.mjs 零改动）。
- `tests/unit/test_geocompute_authz.py`：匿名域断言进位 f1a53effb 契约（`reused`→`completed`，零缓存参与更强口径；owner 域隔离断言原样）。
- `tests/unit/test_geocompute_v7_cluster.py`：`_auth` 参数化 org_id；平台管理员无 org 域；**新增组织管理员 403 负例 ×3**（c3a9cad47 拒绝语义从隐式变钉死）。
- `tests/unit/lib/test_buffer_unit.py`：ft/ft_us 词表演进随动（c087f94c0 + 6c8d87a；真非法单位 `furlong` 拒绝语义保留 + ft/ft_us 正面契约新增）。
- `tests/unit/lib/test_science_temporal_tools.py`：无需改动（产品注解修复后按原断言通过）。
- `tests/unit/bivariate_reliability/`：无需改动（产品白名单修复后按原断言通过）。
- `tests/unit/test_tool_catalog.py` ×2：mapspec/statistics 域扩容后 #981 预算契约随动（域激活 + 注册表在场 + 显式点名必达三重钉；与 D3 同款）。
- `tests/unit/test_pi_vendor_capability_snapshot.py`：vendor/pi 未检出时显式 skipif（CI `submodules: recursive` 在位照跑；gitlink 元数据断言不受影响）。
- `tests/unit/gis_harness/test_planner.py`：CAPABILITY_TOOLS 读前 `get_runtime_manifest(refresh=True)`（runtime_manifest 文档化的测试纪律，消除同 worker 前序测试的顺序污染）。
- `tests/data_operations/test_tools.py`：import_commit_status 有界轮询到终态再断言（同文件 slow_commit 用例同纪律；分片负载下竞态非产品缺陷）。
- `tests/test_adr_numbering.py`：ADR-0336 section 白名单进位（标题补写后核验；12-09 D2 同款）。
- `tests/conftest.py`：补钉 4 个 .env.example 键（`DATA_FABRIC_GLOBAL_OWNER_VISIBILITY=auto`、`SESSION_MODEL_CATALOG_EXTRA=""`、`SESSION_MODEL_TOKEN_CAP_MAX/DEFAULT=0` —— 与 Settings 默认等价）。
- `docs/adr/0336-*.md`、`docs/adr/0337-*.md`：首行标题补写 `# ADR-NNNN：`（正文零改动；编号守卫明文欢迎补写；12-09 D3 同款）。
- 派生物再生成：`docs/catalog/execution-catalog/{summary.md,execution-catalog.manifest.json}`（本波 tier/注解/图预算输入变化）+ `frontend/lib/map-components/component-catalog.generated.json`（12-03 合并漂移孤儿产物，非 quality manifest 族、非任何占用面；差异 = 2 个 hillshade 告警码，additive）。
- 新增：无新文件。

**rebase（master ec60e6d24：含 #2410/#2411 P1/#2412 P5/#2413 P4）后追加清偿**：
- `app/services/gis_harness/intent_semantic.py`：指标名词（GDP/生产总值等 #2409 加入）加 negative lookahead（同句 12 字内有 分布图/比例符号/graduated/proportional 则不算行政统计）+ 新增 `explicit_distribution_map` 规则（SPEC 29，低于数量/统计动作词）——修复 F004/C009 ADR-0092 语义锁回归（C009 矩阵裁决明文「各区+分布图（无统计词）→ 分布族」）。
- `app/api/routes/{atlas_jobs,workflow_schedules,workflow_templates}.py`、`app/services/tool_catalog.py`、`app/services/gis_harness/map_operations/contracts.py`：14 个未注解 def 补类型注解（**纯注解、零行为**；Debt Ratchet 只减不增，不升基线）。
- 派生物终态再生成（refresh_derived_artifacts.py 全步骤）：quality manifests / science catalogs / execution-catalog docs / component catalog / build info（config.schema / app-inventory）/ generated-artifacts 账本。RELEASE_READINESS 保持 P1 版（内容态受 P1 lock 门 fastapi 索引漂移驱动）。

**首轮终验后追加（分片 5/6 交互面）**：
- `tests/test_skills_tool_names_registered.py`：NON_TOOL_IDENTIFIERS 补 #2410 local-geodata.md 的 kwargs 名（parent_name/parent_level/child_level 是数据字段；扫描器按反引号标识符提取，参数名白名单是文件自身设计的机制）。
- `migrations/.alloc.json`：P4 #2413 的 `0118_atlas_v5_workflow_v5.py` 未领号（guard 明文「先领号再写文件」）——补登记 `zcode/p4-atlas-v5-workflow-v5: ["0118"]`（3 行，段位格式不变）。
- `tests/test_generated_files_journeys.py::test_j2_cancelled_delivery_never_mints_url`：按同库 slow_commit 先例阻塞 worker 至取消受理后再放行（消除「合法 completed」二义，把「晚到 success 不复活」路径变确定性）；残留竞态（cancel 受理后仍可能铸币）为交付面专项披露。

**跨波披露（本波零触碰，证据精确）**：
- P5 #2412：ADR-0339 WP6 声明 `scripts/model_catalog_drift_check.py` 与 `.github/workflows/model-catalog-refresh.yml`，但脚本未随 PR 落库（quality_v3 preflight/referenced_files 红；每周工作流将失败）。
- P4/P5 合并债务：dict_str_any 全局 +46（`agent_pi_bridge.py`、`atlas_jobs.py` 等新增面；P5 的 chat/pi_* 明令禁改）→ debt_ratchet 红（P1 棘轮所有权；本波已补 14 个 def 注解）。
- P1：requirements.lock 仅 fastapi 0.167→0.168 索引时间漂移（lock 属 P1 面，本波恢复原版不改）。
- 遗留：`test_gc_process_recovery_review` ×3（spawn-under-pytest 环境面；独立 spawn 复现可达 os._exit(71)，纯净基线同集红）→ 移交 lifecycle 波。

## 验证命令与输出摘要（Test Evidence）

逐文件修复表（分诊类别 / 改动 / 证据）：

| 文件 | 分诊 | 结果（两遍） |
|---|---|---|
| tests/unit/test_raster_runtime_v3.py | 测试过期（#2132 命名 + #2133 NaN） | pass a 39 passed（与 fabric 同批）/ pass b 39 passed |
| tests/unit/test_fabric_arrow_lane.py | 测试过期（Section 44 钉根） | 同上 39 passed ×2 |
| tests/unit/test_tier_guardrail_678.py | 产品元数据回归（棘轮只减不增） | 5 passed ×2（tier-1 43→40，前后值见下） |
| tests/unit/spatial_events/test_invalidation_e2e.py | 测试过期（项目域过滤） | 5 passed ×2（spatial_events/ 全目录 125 passed） |
| tests/unit/test_project_data_refresh_routes.py | 测试过期（#2388 矩阵） | 7 passed ×2 |
| tests/data/test_ingest_seam_v4.py | 测试过期（#2156 P3） | 25 passed ×2 |
| tests/test_issue543_tool_session_ownership.py | 测试过期（#2156 P3） | 16 passed ×2 |
| tests/unit/test_pi_extension_hardening.py | 测试过期（stderr 诊断解耦） | 19 passed ×2 |
| tests/unit/extensions_platform/test_worker_integration.py | **产品回归**（kill 丢 wait） | 14 passed ×2 |
| tests/unit/test_env_hygiene.py | 产品元数据债（4 键） | 4 passed ×2 |
| tests/unit/test_geocompute_authz.py | 测试过期（#2063/#2045 契约） | 28 passed ×2 |
| tests/unit/test_geocompute_v7_cluster.py | 测试过期（平台/组织管理员分域） | 16 passed ×2 |
| tests/unit/test_geocompute_v6_chaos.py::test_delayed_heartbeat_reclaim | 负载序 flaky（单跑绿） | 单跑 1 passed；分片两遍结果见下表 |
| tests/unit/test_mapspec_store.py（jiti 面） | 基线已绿（CI lane 已装 frontend deps） | 21 passed ×2（无 skip） |
| tests/unit/lib/test_terrain_measurements.py | origin 已清偿（6c8d87a ft_us 词表） | 25 passed |
| tests/data_operations/test_scale.py::test_scale_300k_csv_bounded_memory_honest_counts | origin 已清偿 | 1 passed（22s，RSS 有界） |
| tests/test_adr_numbering.py（含 0336/0337 首行标题） | 测试过期/元数据回归（标题守卫） | 9 passed ×2 |
| tests/unit/lib/test_buffer_unit.py | 测试过期（ft/ft_us 词表演进） | 6 passed ×2 |
| tests/unit/lib/test_science_temporal_tools.py | **产品回归**（ADR-0325 注解误压扁平） | 6 passed ×2 |
| tests/unit/bivariate_reliability/test_small_magnitude_breaks.py | 产品疏漏（预览白名单缺 legend_spec） | 3 passed（目录 78 passed）×2 |
| tests/unit/test_tool_catalog.py（#713/#715 ×2） | 测试过期（#981 预算 × 域扩容） | 19 passed ×2 |
| tests/unit/test_pi_vendor_capability_snapshot.py | 环境假设（submodule 未 init → 显式 skipif） | 23 passed + 2 skipped ×2 |
| tests/unit/gis/ test_execution_catalog.py + docs_drift + component_parity | **产品回归**（图索引预算截断）+ 派生再生成 | 20+3+4 passed ×2 |
| tests/unit/gis_harness/test_planner.py::test_capability_map_covers_plan_capabilities | 顺序污染（manifest 缓存；refresh=True 纪律） | 单跑绿 ×2；分片终验见下表 |
| tests/data_operations/test_tools.py::test_import_commit_status_running_then_completed | 竞态（缺有界轮询） | 有界轮询加固（同文件同纪律）；终验见下表 |
| tests/quality/test_generated_artifact_graph.py | **P1 占用面披露**（quality manifest 族 8 文件 stale，12-06 红名单 B 类明文归 P1；纯净基线即红） | 本波零触碰；rebase/ P1 #2411 合入后清偿 |
| tests/test_api_auth_required.py | **P1 归属**（3 个无鉴权路由 = atlas_jobs.py×2 + session_model_views.py×1，任务书明文归 P1） | 本波零触碰；rebase 后复跑，见协调披露 |

棘轮前后值：tier-1 工具数 43 → **40**（上限 40 只减不增；demote 清单见 DECISIONS D3）。
ruff：`ruff check app/ tests/ main.py manage.py` → **All checks passed!**（exit 0）。

分片 1/5/6 两遍运行摘要（CI 分片命令本地 `-n 2` 口径；与 CI 唯一差异 = `--no-cov` 代替 coverage 收集 —— 失败判定面相同，开销差异如实披露）：

| 分片 | 遍次 | 结果 | 失败归属（逐案） |
|---|---|---|---|
| 1 | a | **1 failed / 6536 passed / 20 skipped**（2070s） | import_commit_status（单跑两遍绿；同 worker 单例/to_thread 顺序面） |
| 1 | b | **2 failed / 6535 passed / 20 skipped**（1388s） | closed_loop_via_real_dispatcher + delivery_loop_real_services（a 均绿）；与 a 失败集不相交 |
| 5 | a | **9 failed / 7906 passed / 21 skipped**（1722s） | debt_ratchet（dict_str_any +46，P4/P5 债）、quality_v3 ×2（ADR-0339 悬空脚本，P5）、gc_process_recovery ×3（spawn-under-pytest，基线同集）、alembic alloc（0118 未领号，P4；**已修**）、skills kwargs（#2410；**已修**）、j2 cancelled delivery（交付面竞态；已确定化） |
| 5 | b | **9 failed / 7906 passed**（1599s，与 a 完全同集） | 同上 |
| 6 | a | **5 failed / 5913 passed / 35 skipped**（1374s） | gpu_worker_holds（单跑绿，顺序面）、p4_webhooks（P4 面/顺序面）、live_registry 255>254（**P1 合并点 dd8037ea4 实测同为 255 —— P1 棘轮账差**）、scale_300k（负载 RSS）、multi_pod（hostname 前缀，12-09 基线同集） |
| 6 | b | **7 failed / 5911 passed / 35 skipped**（1381s） | 同上 + behavioral_execution ×3（a 遍全绿，顺序面）；p4_webhooks 翻绿 |
| 5 | post-fix | **10 failed / 7905 passed / 21 skipped**（1676s） | skills + alloc 已清零 ✓；交付族 j1/j2_ticket/j3 由 j2 硬化初始版本的误注入污染（**已修**，清理后 9/10 green）；j2 残留 = 产品契约缺口（见 D17） |

说明：分片 1 两遍的失败集互不相交且每例单跑两遍绿 —— 12-06 D 类「负载型 flaky（单跑全绿，两遍归属不一致）」的严格定义；根因面 = dispatch/import 单例 + xdist 共享 to_thread 执行器在满载 worker 内的顺序交互（P3 的 harness 顺序独立性面）。本波已把 3 例从「稳定红」加固为「偶发」（有界轮询 + manifest refresh 纪律），单例隔离属 P3 专项。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读、独立于实现者）；结论：**ACCEPT**（无需修复）
- 计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×4
- 关键核验（详见 planning/.../REVIEW.md）：全 diff 移除 assert 仅 8 行且均为等价/更强回填（逐行对证）；bind_runtime_context 11 处绑定值=调用值；kill() 恢复行与 d8c855a94 前逐字等价且调用点全部核查（无新死锁）；tier 域标注全部可达（DOMAIN_KEYWORDS 逐键确认）；越权零触碰；沙箱夹具实测零仓库写入；conftest 4 键与 Settings 默认严格等价。
- P3 清偿/披露：
  - `P3-1 raster_v3 finally 引用 try 内变量（失败时 UnboundLocalError 掩盖原始异常）` → 披露为后续波跟进项（分片终验运行中不改测试文件；reviewer 建议守卫，测试仍红仅损失诊断信息）
  - `P3-2 dataset 可达性断言随动（6 核心工具不再钉首轮投影）` → 实证为 #981 预算填充产品演进（旧断言本波之前已红）；「核心接入工具首轮投影」保证自此无测试钉，知会后续波次
  - `P3-3 kill() 持锁 wait ≤5s` → 与回归前行为相同，仅记录
  - `P3-4 data/tmp_v3_tests 旧产物残留（gitignored，沙箱化之前所写）` → 分片运行结束后清理确认

**边界偏差披露（任务书「不改 P1 派生/P4 新功能」的执行口径说明）**：
- 派生文件（quality manifests / science catalogs / execution-catalog docs / component catalog / build info / generated-artifacts 账本）：任务书同批 pr-body-template（2026-12-10 P1 起惯例）明文「合并前先跑 `python scripts/refresh_derived_artifacts.py` 一键再生成」——本波 app/tools 改动改变了这些产物的输入指纹，按惯例由 PR 作者再生成；P1 #2411 已合入，其再生结果为基线。RELEASE_READINESS 保持 P1 版（其内容态受 P1 lock 门 fastapi 索引漂移驱动，锁与内容归 P1）。`requirements.lock` 零改动（已恢复原版）。
- P4/P5 新代码的 14 个类型注解（atlas_jobs/workflow_schedules/workflow_templates/tool_catalog/map_operations.contracts）：**纯注解、零行为**；其合并使 Debt Ratchet 变红，棘轮只减不增 → 补注解而非升基线。P5 的 chat/model_runtime/pi_* 面零触碰（dict_str_any +46 披露）。
- `app/services/local_yearbook.py` 重复 `title` 键一行删除（#2410 合入面；dict last-wins 语义零变化）——ruff 门要求。
- `index.mjs` / `.github/workflows/**` / `frontend/e2e/**` / `SHARD_RED_LIST.md` / `CHANGELOG.md` / `.goal-loop-ledger.md`：零改动。

**验收映射（任务书 Oracle）**：
- WP1–WP7 逐文件绿/skip：见下表与终验分片表。
- 计算.tif tmp_path 承载：`rg -n "tmp_v3_tests" tests/ app/` → test_raster_runtime_v3.py 相对路径经 autouse chdir 夹具解析进 tmp_path；`_calc_outputs` 全域扫描钉哈希命名；无仓库 data/ 写入（`data/tmp_v3_tests` 仅为前史遗留，gitignored）。
- tier_guardrail 棘轮：tier-1 43→**40**（上限 40 只减不增，见 D3）。
- api_auth_required + issue543：42 passed + 16 passed（鉴权/所有权零弱化）。
- ruff：All checks passed!（exit 0）。
- 独立 review：ACCEPT（P0×0/P1×0/P2×0/P3×4 全披露）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB 变更。tier-2 降级改变首轮 schema 注入面（三个工具改经域关键词/list_available_tools 可达；map_command_manifest/audit4/rationalization/structural_perf_gates 本地全绿）；worker kill() 的 proc.wait 恢复使 kill 调用方至多阻塞 5s（SIGKILL 后通常毫秒级返回；与 12-07 前行为一致）。
- 回滚开关：worker kill 回滚 = revert 单文件单 commit；tier 降级回滚 = revert 三个 tools 文件的 tier 注释（各自独立提交）。
- 残余风险：① `test_api_auth_required` 的 3 个无鉴权路由归 P1（本波零触碰，rebase 后复跑）；② v6_chaos heartbeat 例为负载序敏感（单跑绿），若分片两遍同红将升级分诊；③ tier-2 降级对 G29「任务中向用户提问」的可达性影响 —— self-rescue 通道（list_available_tools 恒可见）+ mapspec/dataset 域关键词在位，请 P5 复核。

## Out of Scope

- P1 派生文件/lock/鉴权修复（atlas_jobs.py、session_model_views.py 的 3 路由）/Mypy 与 Debt Ratchet 棘轮/CHANGELOG/production.yml —— 本波零触碰（mapspec CLI lane 缺口核查结论：production.yml Backend Tests 已装 frontend deps，无缺口）。
- P3 分片 4 负载型 flaky / SHARD_RED_LIST.md（本波结果表交 P3 汇总）；P4 atlas/workflow 新功能（ADR-0338）；P5 chat/model_runtime/pi_*/index.mjs。
- DOMAIN_KEYWORDS 关键词表（P1 结构基线输入面）；SHARD_RED_LIST.md 更新（P3）。
