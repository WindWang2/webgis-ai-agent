# PR: feat(GOAL-20261230-A): QA-25 特性闭合与生成文件交付全链——产品 user-wins / 帧渲染收敛 / 9 权威覆盖 / 传输可靠 / 预览安全（ADR-0364, ADR-0365）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal-loop 任务书 GOAL-20261230-A（QA-25 #2570 产品模板 user-first / #2569 帧产品渲染 / spec→style 物化披露 / 9 权威覆盖矩阵 / 下载八路径 / 预览安全），42 项 A1–A7/B1–B7/C1–C7/D1–D7/E1–E7/F1–F7
- Baseline：`origin/master @ b2494b95b`（2026-12-31 执行时实测；任务书快照同 sha，**无漂移**；执行期间 origin/master 未前移，无需 rebase）
- Dedup：同波次兄弟分支 `zcode/f-20261230-b2494b95b`（迁移 0132 modelops_lineage_owner）与 `zcode/p-20261230-b2494b95b`（迁移 0134 pi_runtime_audit_events）——三方文件集零重叠（simulate_merge 除迁移三叉外全轴 clear）。本 PR 管产品模板/帧/物化/生成文件交付；兄弟管 modelops 血缘 / PI 运行时审计。与已合并 #2571（QA-25 campaign 文档）的关系：本 PR 实现其结论

## 根因与证据（Problem Evidence）

1. **case12 聚类专题出 heatmap**：recipe `optional_analysis=["kde_density","hotspot"]`（`recipes.py:1048`）无条件并入计划——展示型 spec 配分析型配方，处方明示跳过仍被计划（`planner.py` 原 L992-994 `if extra not in capabilities: append`，零语义门）
2. **case12 components=0**：`tool_map_product.py` E-7 组件保全白名单缺 `param_slider`——产品组装把滑块当候选浮层一并摘除
3. **#2569 帧假 live**：`frame-viewport.tsx` resolved 事实**回填 desired**（r27/r4 徽标漂移根因）；且物化差集基准是 runtime `getAppliedSpec()`（账本）——**MapLibre `Style.addLayer` 对校验失败层 fire ErrorEvent 后静默 return 不抛错**（`maplibre-gl/src/style/style.ts:1194-1195`），runtime 不进 catch、账本无记录、applied 照常推进、地图上无此层 → 假 live
4. **#2569 症状 a 活帧仅底图**：`hudOwnedRefs` 以 ref 存在性判挂靠，不看 payload 可用性——ref-source-resolver 据此跳过拉取（`ref-source-resolver.ts:248`）
5. **temporal 假阳性截断**：`len>=50` 启发式把恰好 50 个 job 报 truncated
6. **下载故障无恢复路径**：面板 409/410 归通用"请重试"，无一键重铸；票据 sig 经 uvicorn access 日志面可泄（`TransportQueryFilter` 既有设施但无契约钉死）
7. **rerun 参数名错误静默无渲染**（case12 r6）：422 只回通用文本，滑块面板不披露有效参数名

## 改动清单（Architecture & Files）

**组 A 产品 user-wins（ADR-0364）**
- `product_templates.py`：数据语义×主表达兼容矩阵词汇（`DATA_SEMANTIC_CATEGORICAL/CONTINUOUS_DENSITY`、`data_semantics_conflict`、`template_primary_conflict`、`data_semantics_from_query`——只认用户显式措辞，双信号 categorical 优先）；新增纯函数 `split_optional_analysis(optional, query, *, present)` 密度能力 opt-in 门
- `template_selector.py`：`select_product(..., data_semantics=)` 冲突模板排除带 `excluded_data_semantics` 证据
- `planner.py`：接线 opt-in 门，跳过显式记 `plan.skipped_capabilities`（不静默）；密度门逻辑抽入 product_templates 纯函数（god_modules 棘轮：净 +13 行全为契约字段/接线）
- `tool_map_product.py`：`_has_cluster_semantics` 聚类语义压制 heatmap；E-7 白名单补 `param_slider`（组件存活）；`_record_expression_audit` best-effort 审计 writer
- `analysis_cartography_converter.py`：产品来源（`algorithm=="webgis_map_product"`）不 pin `visual_heatmap`
- `design_candidates.py` + `layer_manager.py`：`close_design_candidates_overlay` + finalize 自闭合回执
- `tool_map_design_select.py`：`action="dismiss"`

**组 B 帧渲染收敛**
- `frame-grid.tsx`：`hudOwnedRefs` 经 `hasUsableHudRefPayload` 过滤（症状 a 根因）；`settledClean` 补 dataRev；已活帧点击 → `requestReconcile`；快照捕获失败 typed 记账
- `frame-viewport.tsx`：B5 实测物化三道门——差集基准为**真实地图**逐层 `map.getLayer(id)`（非 runtime 账本；非 `getStyle()`——#462 热路径禁深克隆）；`reconcileNonce` + `requestReconcile` handle
- `frame-snapshot-store.ts`：`captureFailures` 计数 + `recordCaptureFailure`

**组 C 物化披露**
- `runtime.ts`：逐层 addLayer **抛错**账本 `layerAddFailures` + `getLayerAddFailures()`（口径边界成文：静默拒绝不进账本）
- `runtime-evidence.ts`：observation `materialization` 块（expected_count/complete/missing_layers typed 原因 ≤32：`add_failed`/`style_not_ready`/`source_missing`/**`not_in_style`**——MapLibre 静默拒绝特征档，零 unknown 兜底）
- `analysis_rerun.py`：422 `UNKNOWN_ARGUMENT_NAMES` 带 `unknown` + `valid_parameters`；`param-slider-panel.tsx` 可操作披露

**组 D 9 权威覆盖（ADR-0365）**
- `producers.py`：`_temporal_total_job_count` 精确计数（经 store 公开导出面 `media_root/owner_key/read_json`），`> 50` 才 truncated
- `generated-files-delivery-ops.md`：9 权威覆盖矩阵节 + temporal 显式截断语义 + atlas manifest（点号 stem）边界闭合 + 409/410 排查行

**组 E 传输可靠**
- `generated-files-panel.tsx`：409/410 typed 通知（`ticketStale`，role=status 非 alert）+ 一键重铸（thunk 点击时按 id 从目录重取；在途 disabled；file/member 双路径）
- `messages/{zh-CN,en-US}/chat.json`：`ticketStale`/`retryDownload`
- 过期票保持 **404 fail-closed**（不升 410——会泄漏票据状态；#2311/J3 对抗矩阵钉死）

**组 F 预览安全**
- `generated_files_tools.py`：新 Agent 工具 `check_download_eligibility`（refs-only：status/file_id/downloadable/blockers/lifecycle/verified_outcome/attestation/size_bytes/media_type/retention/hint；零 URL/票据/服务器路径/字节）+ `_retention_note`

**迁移 + 文档**
- `migrations/versions/0133_product_expression_audit.py`：append-only 审计表（§4 `_table_exists` 共存守卫，对齐 0123/0132 仓约定）+ ORM `ProductExpressionAudit` + SQLite 水位上抬 `0133`
- ADR-0364/0365、UBIQUITOUS_LANGUAGE 两节、CONTEXT.md 尾段
- 旅程 j97/j98/j99/j103/j104/j105（mock 档，**零固定 sleep**）+ registry 6 条

**新增**：19 文件（4 后端测试、1 前端测试、6 旅程、迁移 0133、2 ADR、planning 5 件）
**修改**：42 文件（零改动红线文件 0 触碰）

## 验证命令与输出摘要（Test Evidence）

**未使用 CI，验收全部来自本地命令。**

- `pytest tests/test_generated_files_qa25_closure.py tests/unit/test_map_product_cluster_user_wins.py --no-cov -q` → 20 passed
- `pytest tests/test_generated_files_tools.py tests/test_generated_files_qa25_closure.py tests/unit/test_analysis_rerun_route.py tests/unit/gis_harness/{test_template_catalog,test_plan_graph}.py tests/unit/test_map_product_cluster_user_wins.py --no-cov -q` → 94 passed
- `pytest tests/unit/test_review_migration_cutover.py tests/test_alembic_metadata.py --no-cov -q` → 19 passed
- `pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py --no-cov -q` → 12 passed
- `pytest tests/test_generated_files_*.py --no-cov -q` → 73 passed（零回归）
- `pytest tests/test_root_logging_installed.py --no-cov -q` → 17 passed（sig 脱敏 2 例）
- `alembic upgrade head` → `0131 → 0133`；`downgrade -1` → 表删；`upgrade head` → 复建；预建表（create_all 共存）+ 版本回退 → upgrade 无重复建表；`alembic heads` → `0133_product_expression_audit (head)` 单头
- `python scripts/alloc_migration.py --check` → `OK: 121 个迁移通过领号/唯一性/单头检查`
- `vitest run components/map/frames/frame-viewport.test.tsx` → 11 passed（含源码级 #462 不变式；**突变验证**：注入 `getStyle(` → 1 failed / 恢复 → 11 passed；回退旧账本 Oracle → 静默拒绝测试 1 failed）
- `vitest run components/map/frames/frame-grid.test.tsx` → 10 passed
- `vitest run lib/mapspec-runtime/{runtime,runtime-evidence}.test.ts` → 58 passed
- `vitest run components/chat/generated-files-panel.test.tsx` → 13 passed
- `playwright test --grep "journey-97|journey-98|journey-99|journey-103|journey-104|journey-105"` → **6 passed**（两遍一致：26.0s / 54.3s）
- `pnpm run test:ci` → 8204 passed / 1 failed / 1 expected fail（见回归）
- `pnpm run typecheck` → 本 PR 文件 0 错（修 2 处：frame-viewport.test `orig?.` / param-slider mock `ApiError` 签名对齐真实 `(status, statusText, body)`）
- `eslint <本 PR 22 前端文件> --max-warnings 0` → 0 错 / 1 警告（`frame-grid.tsx:157` unused-disable 指令，**master 同位同警**，非本 PR 引入）
- `ruff check app/ tests/ scripts/ main.py manage.py` → 16 错 = **纯净 master 基线 16**（stash 对照；本 PR 命中 5 文件全修，零新增）
- `python -m mypy` → Success: no issues found in 42 source files
- `python scripts/debt_ratchet.py check` → 本 PR 文件 0 命中（`runtime.test.ts` 2 处 `any` 已修；`planner.py` god_modules 2204>2162 为 master 既有，本 PR 净 +13 全为契约字段/接线）
- `python scripts/simulate_merge.py --branches zcode/a-…,zcode/f-… --stdout` → `ok:false`，唯一 blocking `migration_forked_down`（0132/0133/0134 三叉挂 0131）；其余 12 轴 clear；`api_route_cochange` advisory（`analysis_rerun.py` 兄弟亦改）
- `python scripts/simulate_merge.py --branches zcode/a-…,origin/zcode/p-… --stdout` → 同形（0134 三叉）
- `git diff --check origin/master...HEAD` → 空；所有权清单外文件 → 0；禁用词 → 0（61 文件全扫）

**回归（基线既有失败，均经 `git stash -u` 干净 master 同口径复现）**：
- `ci-local.sh --fast` 在 ruff 阶段中止——master 纯净基线本身 16 ruff 错即中止；本 PR 逐阶段复跑如上
- `no-fixed-sleep-budget`：单元固定延时 84>83 **master 既有**（stash 复现 1 failed）；`waitForTimeout` 项本 PR 清零后转绿
- `use-sse-stream.explorer.test.ts`：`onAuthIdentityLeft` mock 缺失，**master 既有**（文件未触碰，stash 复现同错）
- `test_api_docs_drift` / `endpoint-scope-matrix`（`POST /analysis/rerun` 无 scope 规则）/ typecheck 6 文件 / eslint `legends.tsx` 3 错 / dependency-bounds sqlalchemy / debt-ratchet 5 文件——**全部 master 既有**
- `refresh_derived_artifacts.py --check`：漂移列表 **master 10 = 本 PR 10，新增 0**——`api-docs`、`QUALITY_MANIFEST.md`、`QUALITY_REPORT.md`、`endpoint-scope-matrix`、`execution-catalog-docs`、`field-contract-snapshot`、`generated-artifacts.json (staleness)`、`lockfile-freshness`、`openapi-snapshot(显式闸)`、`RELEASE_READINESS`；指纹已变需再生：`CONTRACT_DRIFT_REPORT.md`/`quality-manifest.json`/`contract-drift-report.json`/`QUALITY_MANIFEST.md`/`CAPABILITY_CATALOG.md`。**按任务书不再生**（合并前由集成者跑 `refresh_derived_artifacts.py`）

**纪律**：本地串行；`--no-cov`；单文件定向命令 ≤10 分钟超时；`ci-local --fast` 仅终验 1 次；`pnpm run build` 0 次（未改构建面）；并行度 ≤2；未读 CI

**关键 Oracle 两遍一致**：6 旅程 6 passed ×2；closure 14 passed ×2；frame-viewport 11 passed ×2（突变前后）；alembic 往返 ×2

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读子代理（Explore，63 次工具调用，仅 git diff/show/log + Read + grep；未跑测试、未读 CI），独立于实现者
- 结论：**ACCEPT-AFTER-FIXES** → 清偿后 **ACCEPT**
- 计数：**P0 ×0 / P1 ×8 / P2 ×14**
- 逐条清偿：
  - `P1-1a frame-viewport.test 排中律恒真` → 删，改 `resolvedSpecRevision toBe(-1)` + `getLayer('layer-bad')` 被查询 → frame-viewport 11 passed
  - `P1-1b tools 测试 "不" in desc 恒真且从未 dispatch` → 新增真实 `registry.dispatch` 测试（patch `resolve_file_detail`/`get_thread_async_engine`）钉**精确键集** + 零凭据面 → tools 6 passed
  - `P1-1c rerun || True` → 改 `radius_m in message` + `半径 not in message` → 15 passed
  - `P1-2 B5 getStyle() 违反 #462 热路径` → 改逐层 `map.getLayer(id)` + 删回退死代码 + 源码级不变式测试（突变验证）→ 11 passed
  - `P1-3 C2 账本注释虚假 + 静默拒绝落 unknown` → 注释改真实口径边界 + runtime-evidence `not_in_style` 原因档（零 unknown 兜底）+ 单测 → 13 passed
  - `P1-4 frame-grid B4b >=4 不能区分漂移` → 改精确 `toBe(liveGen)` + 无条件断言 + 删 FETCH_LOG → 10 passed
  - `P1-5 test_group_expansion 名实不符` → 改名 + docstring 指向真实行为测试 → 14 passed
  - `P1-6 j105 toHaveCount(0) 零区分力` → 鉴权 fetch 取字节 + 零主框架导航 + URL 不变 → passed
  - `P2` 10/14 清偿：retry 闭包 → thunk 按 id 重取 + 在途 disabled（member 路径同步，typecheck 抓出）；j99 注释/registry 标题失实修正；j97 类型补 `taskId`；j103 措辞改可证事实；`split_optional_analysis` optional 内去重；迁移 0133 补 §4 共存守卫（往返 + 预建表路径实跑）；`ProductExpressionAudit` 入 `__all__`；空行；调试残留
- 未清偿项（4，如实 + 归属）：`P2-11 analytical_density 不在 opt-in 门`（产品语义判断，归产品确认后另 PR）· `P2-12 _temporal_total_job_count O(N) 无界`（与 store.list_jobs 同口径，加帽会让 truncated 重新失真，归 temporal store 线）· `P2-13 hover 负断言固有弱`（命中测试精确，后续补转换断言）· `P2-14 首提交信息过度声明`（"logging_config 整段剥 query"——文件未改，`TransportQueryFilter` 为 master 既有设施，本 PR 仅加 2 个 pin 测试；"二进制地理格式仅下载"——`preview.py` 未改，F3 仅 pin 既有行为；**由本 PR 正文纠正，不重写历史**）
- 全文记录：`planning/GOAL-20261230-A-QA25-FEATURES-FILE-DELIVERY/REVIEW.md`

## 风险与回滚（Compatibility & Rollback）

- **兼容性**：全 additive——新表（append-only 审计）、新 plan 字段（`skipped_capabilities` 默认空 = 历史形状）、新 observation 块（`materialization`）、新 Agent 工具（refs-only，tier 2）、新 i18n 键；422 响应新 `detail.code`（原为通用文本）；零 REST 端点新增、零 GC/删除通道、零新依赖
- **行为变化（有意）**：展示型 query（无显式密度措辞）下 recipe `optional_analysis` 的 `kde_density/hotspot` 不再计划（记 `skipped_capabilities`）；聚类语义层存在时 heatmap 主表达被压制；产品组装 finalize 自动闭合候选浮层；帧 resolved 徽标改实测（不再回填 desired——**用户可见变化**：徽标可能短暂落后于 spec 提交，直到 reconcile 落定）
- **回滚开关**：无 env flag；回滚 = revert 两 commit（`39d67ea40` + `9522218af`）。迁移 0133 downgrade 删表（审计行无业务依赖）
- **迁移合并顺序（集成者必读）**：本 PR `0133.down_revision=0131`；兄弟 f `0132→0131`、p `0134→0131` 三叉。按 `docs/dev/migration-protocol.md` §6：号各异非撞号（§6.1 不适用），为并行开发正常多头；**本分支内单头**（`alembic heads` = 0133）。收敛义务在**后合入者**：改 `down_revision` 指向前者头，或加单行元组 merge revision（§6.2）。`.alloc.json` 三方 segments 必冲突（设计如此——撞号预警）
- **残余风险**：`planner.py` 净 +13 行（god_modules 棘轮 master 既有红，本 PR 不恶化门状态但增量大）；`_temporal_total_job_count` 每次 catalog O(N)（与既有 `list_jobs` 同口径）；`analytical_density` 是否应纳入 opt-in 门待产品确认；master 既有 gate 失败清单（见回归节）需另线清理，否则 `ci-local --fast` 在 master 上亦红

## Out of Scope

- **`CategoricalLegend` 缺 `categories` 崩图**（越界发现 #1）：后端 `legend_spec` 为无类型 `Dict`，categorical 图例缺 `categories` 可上线；`categorical-legend.tsx` 直接 `categories.map` → 整图落入地图错误边界。`components/map/legends/` 非本 PR 所有权 → 归 carto 线
- **flat-id spec 层 `interactiveIds` 空**（越界发现 #2）：仅经 mapspec 挂载的 flat-id 层入 HUD 后 `interactiveIds` 仍 `[]`——`queryRenderedFeatures` 命中但悬停无弹窗。`map-panel.tsx`/`interactive-ids.ts` 非本 PR 所有权 → 归地图交互线；popup 的 Oracle 由单元测试 `hover-tooltip-overlay.test.tsx` 3 例承担
- 迁移三叉收敛（§6.2 merge revision）→ 归集成者，按合入顺序
- 派生工件再生（`refresh_derived_artifacts.py`）→ 合并前集成者
- master 既有 gate 失败（ruff 16 / eslint legends / typecheck 6 文件 / api-docs drift / scope-matrix / sleep 单元延时 / dependency-bounds / debt-ratchet 5 文件）→ 各线所有者
- `>64MiB` 全量 sha256 证据（本 PR 保持 `stat_only` 不升格——设计决策，非缺口）
- 410 升格（过期票保持 404 fail-closed，安全姿态不变）
