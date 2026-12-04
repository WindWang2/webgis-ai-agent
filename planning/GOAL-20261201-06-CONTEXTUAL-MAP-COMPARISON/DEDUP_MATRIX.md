# DEDUP_MATRIX — 排重与复用裁决

标签：`reuse` 直接复用 ｜ `deepen` 在既有实现上补边界/接线 ｜ `missing` 确实不存在 ｜ `already delivered` 已由他线交付 ｜ `blocked` 受阻。

| # | 能力 | 裁决 | 证据 file:symbol | 说明 |
|---|---|---|---|---|
| 1 | swipe / side-by-side 双图 | `reuse` | `frontend/components/map/comparison/comparison-view.tsx`（582 行） | 不做第二套双地图组件；在其上增量。 |
| 2 | 相机同步 pan/zoom + 防回环 | `reuse` | `comparison-sync.ts: resolveSyncPair / readCamera / applyCameraPatch` | 纯函数幂等收敛 + `isSyncing` 回声门。 |
| 3 | bearing/pitch 独立同步维度 | `missing` | `resolveSyncPair` 把 bearing/pitch 归入 `syncPan` 分支 | 新增按维度解析的纯函数（同文件加性）。 |
| 4 | 时间联动 / 独立时相窗格 | `missing` | `comparison-view.tsx: filteredSpec` 只走 `composeLiveMapSpec`，**未**调用 `applyTemporalToSpec` | 主图 `map-panel.tsx:961` 注入帧过滤，副图不注入 → parity 缺陷（红测钉住后修）。`temporal.compare.frame_id_b` 目前仅在时间控制器显示标签（`temporal-time-controller.tsx:191`），无第二窗格。 |
| 5 | 时相过滤编译器 | `reuse` | `frontend/lib/temporal-map/filter.ts: applyTemporalToSpec(spec, config, frame?)` | 纯函数，已支持帧覆写参数 → pane 独立时相零新增算法。 |
| 6 | pane 身份 / 来源绑定合同 | `missing` | `workbenchSlice.ts: ComparisonState`（仅 layer id + sync + position） | 新增版本化 typed binding（view_id 稳定、不随左右交换变化）。 |
| 7 | 副图层族过滤 + 共享 ref 缓存 | `reuse` | `comparison-view.tsx: filteredSpec`；`lib/mapspec/ref-source-resolver.ts` | 数据 payload 不复制。 |
| 8 | 副图图例 | `reuse` | `LegendStack`（HUD 行按族过滤） | 候选独有层无 HUD 行 → 披露「图例仅覆盖当前工作区图层」。 |
| 9 | 活地图实例预算 | `reuse` | `components/map/frames/frame-instance-registry.ts`（`register(kind,key)`、`DEFAULT_LIVE_MAP_BUDGET=2`） | 对比副图已登记 `('comparison','comparison')`。 |
| 10 | 单画幅活地图视窗（登记 / WebGL 重建 / 挂载事实 / 快照捕获） | `deepen` | `components/map/frames/frame-viewport.tsx` | 以加性可选 props（点击/移动钩子、实例类别）复用为 pane host；现有 `ComparisonView` 的副图无 WebGL 丢失处理。 |
| 11 | 多写者相机回声门 / 代际守卫 | `reuse`（范本） | `components/map/frames/frame-camera-hub.ts`（`applying` 门、generation） | 同构实现 pane 同步控制器。 |
| 12 | 副图点选 / 悬停 | `missing` | `comparison-view.tsx` 的副图 `<Map>` 无 `onClick/onMouseMove` | 接 selection-store（同一权威）+ pane 归属观察。 |
| 13 | 选择单真相 / 句柄 / 截断披露 | `reuse` | `lib/selection/selection-store.ts`（≤50 ids、predicate、handle）；`app/services/selection_handles.py` | 不扩 `SelectionContext` 形状；pane 归属另存有界观察。 |
| 14 | 视口空间上下文 | `reuse` | `lib/selection/viewport-context.ts` | pane 视口以有界观察记录，不写 ledger 逐帧。 |
| 15 | 交互摄入（`comparison_mode_changed`） | `reuse` | `lib/interaction/bus.ts`、后端 `interaction_ir/contracts.py`（闭合键集） | 不改 IR 词表/manifest。 |
| 16 | 候选隔离 / 基准 / staleness / 锁 / 采纳 / 对比 | `reuse` | `app/services/scenario_harness/*`、`app/services/simulation/whatif/branch_manager.py`（ADR-0303） | 不重造 runtime；只在其上加只读审阅投影。 |
| 17 | 候选只读地图预览接口 | `missing` | `app/api/routes/scenario_harness.py` 仅 overview/compare/candidates/execute/adopt/revert/locks；ADR-0303 §边界「派生会话 id 过不了 require_owned_session」 | 父会话授权内的最小只读投影（候选归属校验 + 分支 MapSpec + 受约束 ref 解析）。 |
| 18 | 视图史代 / 命名锚点 / 数据版本 pin / 恢复预览 | `reuse` | `app/services/gis_situation/view_history.py`（`ViewAnchor`、`collect_data_revisions`、`verify_pinned_data_revisions`）；`app/api/routes/view_history.py` | 锚点作为 pane 来源：相机 + 版本重验；历史字节仅 checkpoint 可读时提供。 |
| 19 | 历史 MapSpec checkpoint 探测 | `reuse` | `app/tools/view_history_tools.py` 同款 `agent_undo.undo_points_of` + `checkpoints/{id}/mapspec.json` | 复用同一读取口径（只读）。 |
| 20 | 两期对照（写 MapSpec `temporal.compare` + 共享分级） | `reuse` | `app/services/gis_harness/temporal_products/service.py: compare_temporal_view` | 作为右窗格默认独立时相来源；不为审阅写 MapSpec。 |
| 21 | pane 级可比性证据 / 指标 | `missing` | scenario `CandidateDiffRow.incomparable_reason` 仅候选级；无 pane 级（范围/时相/分级/单位/数据版本）证据 | 确定性规则，复用既有 aggregate/count/field contract 事实；未知如实 `unknown`。 |
| 22 | Agent 对比工具 / 指代解析 | `missing` | 仅有 `scenario_mode`（MapSpec 字段）与 `temporal_view_compare` ack | 经现有 ToolRegistry 增量 4 工具；命令经 `app/contracts/map_commands.py` 登记。 |
| 23 | GISSituation 对比投影 | `missing` | `app/services/gis_situation/contract.py: AnalysisContext.scenarios`（加性 `SitFact` 先例） | 同法加 `analysis.comparison`。 |
| 24 | 命名比较现场保存/恢复 | `missing` | `ViewAnchor`（extra=forbid，单相机）无法承载双窗格绑定 | 有界命名现场注册表（refs-only，map_state 分键；非第二视图史）。 |
| 25 | swipe 导出合成 | `deepen` | `lib/map-kit/exporter.ts: composeComparisonOnExportCanvas`（不分 kind） | side-by-side 几何需测试裁决并修正；补来源/时间/可比性披露。 |
| 26 | 多画幅产品 / 逐帧验证 / 多帧导出 | `reuse` | `frontend/components/map/frames/frame-grid.tsx`、`app/tools/frame_product_tools.py`（ADR-0299） | 合法（非审阅）对比绑定可提升为 2 帧产品，走既有出版链。 |
| 27 | 生成文件 / 下载票据 | `already delivered` | #2311（merged） | 只消费，不改。 |
| 28 | 纸面编辑 / 排版引擎 | `already delivered` | #2315（merged） | 不做排版；只消费。 |
| 29 | 属性表 / 字段联动 | `already delivered`（in flight） | #2314（open draft） | 全部回避其文件；不依赖其合入。 |
| 30 | Pi host / vendor / 原生工具发现 / codemode | `already delivered` | #2298 / #2313（merged） | 不改；新工具走 deferred 超集注册，绝不进 `NATIVE_TOOL_NAMES`。 |
| 31 | 数据预检 / 预测算法 / raster 算法 | `already delivered` / 他线 | #2296 / #2304 等 | 仅消费既有 CRS/单位/时间证据与可用 refs。 |

## 替代验收（紧邻真实不足）

全部实质目标并未完成：现有体系只是「同一 committed MapSpec 的层族并排」。本线增量 = WP02–WP12 所列缺口；不以既有 side-by-side 充作新增。
