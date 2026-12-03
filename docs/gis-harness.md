# GIS Harness —— GIS 领域智能层

> 状态：已实现（2026-08）。代码：`app/services/gis_harness/`。
> Spec：`specs/gis-harness-cartography-recipes-spec.md`。

## 1. 定位

Pi（Agent Runtime）负责语义理解与工具调用发起；**GIS Harness 负责 GIS 领域
智能**——意图解析、制图方法（Recipe）选择、资格判定、回退决策、产品规划、
组件组合与证据。Harness 不执行工具、不持有 runtime state：执行仍归
`ToolDispatchService`，制图期望状态仍归 MapSpec（唯一 desired cartographic
state）。

```
Natural Language
      ↓  webgis_map_intent（确定性 resolver + LLM hint 显式合并）
MapRequestIntent
      ↓  Recipe selection（确定性排序；agent 可建议，代码裁决）
CartographyRecipe（候选）
      ↓  数据工具执行（Pi/ChatEngine → ToolDispatchService，能力面不变）
Spatial Profile（ref descriptor 派生，零全量扫描）
      ↓  Recipe Eligibility 复检（几何/最小点数/字段 —— 代码侧确定性）
MapProductPlan（终稿，含 fallback 决策记录）
      ↓  webgis_map_product（角色绑定 + 缺层补齐 + 组件落 MapSpec）
MapSpec（layers + layout.components）
      ↓  既有编译/渲染链
MapLibre live 渲染 ─ export（同一份组件描述）
      ↓
PiAgentHarness Evidence（Intent/Recipe/Fallback/Component/Completeness）
```

## 2. 职责边界（不变量）

| 概念 | 职责 | 代码 |
|---|---|---|
| Pi | Agent Runtime（语义、发起调用） | `vendor/pi` + `app/agent_pi_bridge.py` |
| GIS Harness | 领域智能：intent/recipe/eligibility/fallback/plan/components/evidence | `app/services/gis_harness/` |
| ToolRegistry | GIS 能力面 | `app/tools/registry.py` |
| ToolDispatchService | 执行 + ref + evidence（未改架构） | `app/services/tool_dispatch_service.py` |
| MapProductPlan | GIS/制图执行计划（期望产品，非工具脚本） | `gis_harness/planner.py` |
| MapSpec | 唯一制图期望状态（含 `layout.components`） | `app/services/mapspec/` |
| MapLibre | Runtime renderer | `frontend/` |
| PiAgentHarness | Evidence + Evaluation | `app/lib/harness/` |

## 3. 热力半径契约（P0 修复）

历史问题：`radius` 一词同时承担米（工具 schema，raster 模式真实消费）与像素
（native 渲染链路消费）两种语义，各层用互斥的隐式猜测（`>100 回落 30`、
`4–60 直通`、`15 兜底`……六个约定并存）消化同一个数字。

契约（`app/lib/cartography/heatmap_contract.py`，前端镜像
`frontend/lib/map-kit/renderer.ts::resolveHeatmapRadiusPx`）：

- **`radius_px`** —— 视觉热力核半径，MapLibre 屏幕像素，默认 30，clamp [4,80]；
- **`bandwidth_m`** —— 分析密度带宽，米（raster/grid 的 `sigma = bandwidth /
  cell_size` 真实输入），默认 1000；
- **legacy `radius`** —— 唯一归一化边界消化：`bandwidth_m = radius`（尊重
  schema 米语义）；视觉半径在 4–60 历史直通窗口内延续 px，超窗回落默认 30px
  并携带 `legacy_radius_visual_default_applied` 迁移警示。**米值绝不再被当作
  像素消费**（测试证明 1000 ≠ 1000px：`tests/unit/test_heatmap_contract.py`）。

核心链路（converter / palettes / renderer / adapter / export）只消费显式
字段。MapSpec 热力层新增 `heatmap` 兄弟键（与 `legend_spec` 同先例，不进
MapLibre paint）记录 `{radius_px, bandwidth_m, radius_source}` 供审计与 HUD
投影（`_runtime_patch` → `style.radius_px`）。

## 4. MapRequestIntent

`gis_harness/intent.py`。typed（Pydantic）/ serializable / deterministic 的
意图契约：`scope / subject / entity_type / geometry_expectation / task /
measure / group_by / analysis_intents / cartography_intents / output_intents /
export_intents / confidence / assumptions / matched_rules`。

确定性 resolver（规则序 = 特异性，先命中先停；无命中兜底
distribution_overview 并显式记录 assumption）。LLM hint 经
`merge_intent_hints` 白名单合并，全部记录进 `hint_applied`；护栏：**定量密度
（analytical_density）不可被 hint 降级为视觉任务**。

关键判定（Golden Cases）：

| 请求 | task | 主表达 |
|---|---|---|
| 成都小学的分布情况 | distribution_overview | 热力 + 点 + 行政聚合候选 |
| 成都各区小学数量 | administrative_statistic | 行政聚合 + choropleth |
| 成都每平方公里小学密度 | analytical_density | 定量密度（非视觉热力） |
| 成都小学哪里最集中 | concentration_analysis | KDE/热点族 |
| 给我看看成都小学 | simple_view | 轻量点图（不过度分析） |

## 5. CartographyRecipe

`gis_harness/recipes.py`。Recipe 描述「怎么制图」：intent 匹配面、几何要求、
eligibility 规则（`visual_heatmap: min_points=10 ∧ geometry=point` 等）、
preferred/optional analysis（**能力 id，非工具名**）、primary/secondary
cartography、默认组件、声明式 fallbacks、export profile。

注册表仿 TemplateRegistry 的 indexed 思路（O(1) by id + by task）。
首批 8 个：`poi_distribution_overview`、`point_density`、
`administrative_choropleth`、`categorical_distribution`、`hotspot_analysis`、
`proximity_analysis`、`accessibility_analysis`、`raster_distribution`。

**eligibility 是代码侧确定性检查**（`check_eligibility`），输入是 Spatial
Profile（descriptor 派生）；agent 只能建议 recipe，不能取代检查。数据回来后
必须复检（`MapProductPlanner.finalize_with_profile`）——
point_count=7 自动禁用热力层、升级点图为 primary，并记录结构化 fallback
证据 `{from, to, reason_code, evidence}`（如
`INSUFFICIENT_POINTS: {point_count: 7, min_points: 10}`）。

## 6. MapProductTemplate / MapProductPlan

- **MapProductTemplate**（`product_templates.py`）：完整产品组合的描述——
  recipe + 图层角色（primary/secondary/reference）+ 组件 + 输出物。描述
  **期望成果**而非工具调用序列；工具解析由 `CAPABILITY_TOOLS` 能力表在执行
  期完成（工具替换时模板无需重写）。
- **MapProductPlan**（`planner.py`）：`plan_from_intent`（draft，数据未到手）
  → `finalize_with_profile`（eligibility 复检 + 图层裁决 + 终稿组件 + 完整
  性评估）。plan_id 由 (query, recipe) 决定性派生 —— 可回放、可 diff。

## 7. CartographyComponent 与组件化制图

`gis_harness/components.py`。统一 schema：`id / type / enabled / position /
priority / style / options / compatibility`。首批类型：basemap、legend、
continuous_colorbar、categorical_legend、north_arrow、scale_bar、title、
subtitle、annotation、graticule、map_border、attribution、statistics_panel、
chart_panel、export_layout。

- **legend ≠ colorbar**：choropleth（分级）→ 离散 legend；heatmap/连续栅格 →
  continuous_colorbar；分类专题 → categorical_legend。由 Recipe/主表达决定。
- **组件可替换**（§11）：「换一个指南针」「色条竖向」「比例尺左下」「不要
  指南针」= `mutate_component` 局部突变，只动命中组件，绝不触发数据重查/
  重分析（`webgis_component_update` 工具 + 突变证据
  `component_mutation_evidence`，断言图层数不变）。
- **组件进入 MapSpec**：`layout.components`（与 legend/controls 并列；
  lifecycle `SetLayoutIntent` 事务化写入 + priority/id 稳定排序；非法条目
  原子拒绝）。live 渲染（`frontend/components/map/map-spec-chrome.tsx`）与
  export（`exporter.ts` 读取组件作为默认 title/compass/scalebar）共用同一份
  —— **Live 与 Export 不再是两套版面参数**。

## 8. Agent 工具面（3 个新工具，tier-2）

- `webgis_map_intent(query, hints…)` —— 意图 + 候选 recipe + 计划骨架 +
  能力→工具解析。确定性、无副作用。
- `webgis_map_product(query, session_id, layer_ids / primary_ref / overlay_refs,
  title…)` —— 复检资格、绑定已有图层角色（按类型确定性映射
  heatmap→primary / circle→point_overlay / fill→choropleth）、补齐缺失图层
  （经既有 converter 授权）、写 `layout.components`、返回完整产品证据。
- `webgis_component_update(component_id|type, enabled/position/style/options)` ——
  组件局部突变。

`webgis_map_product` 的 ref 参数在 registry 解引用 skip-list 中
（`primary_ref` / `overlay_refs`），ref 游标不被透明内联为大 payload。

## 9. Harness Evidence

扩展（不建第二套 evaluator）：`ToolCallEvidence.map_product`（新
`MapProductEvidence`，有界转录 `map_product_evidence`：intent_resolution /
recipe_selection / recipe_eligibility / fallback_decisions /
component_selection / completeness）。Pi bridge 与 legacy seam 均转发该键。
新维度 `MapProductCompleteness`（阈值 80）：**仅有产品证据时评估；无证据
run 豁免（not_applicable_exempt），绝不为 PASS**（`require_map_product=True`
可收紧为策略失败）。

## 10. 地图模型库（Map Model Library，2026-08 增补）

`app/lib/cartography/model_library.py`（机器可读的权威目录，不是第二套执行引擎）：

| 制图类别 | 模型 id | MapLibre 图层 | 框架对照 | 色系 | 能力解析 |
|---|---|---|---|---|---|
| 热力概览 | `visual_heatmap` | `heatmap`（radius 屏幕像素） | deck.gl Heatmap / kepler heatmap / QGIS heatmap | 感知均匀 `classic/magma/viridis` | `heatmap_data` |
| 行政分级 | `administrative_choropleth` | `fill` + 渐变填充 | kepler geojson / QGIS graduated / GeoDa choropleth | sequential `YlOrRd/Blues/Greens` | `spatial_aggregate` + `admin_boundary` |
| 格网聚合 | `aggregate_grid` **(新增)** | `fill` | deck.gl HexagonLayer/GridLayer / kepler hexbin | sequential `YlOrRd` | `grid_binning→h3_binning/fishnet_grid` |
| 比例符号 | `proportional_symbol` **(新增)** | `circle`（面积∝value，半径∝√value） | deck.gl Scatterplot / kepler point size | sequential `Blues` | `poi_query` |
| 分类专题 | `categorical_thematic` | `fill` | QGIS categorized / GeoDa Unique Value | qualitative `Set1/Set2/Dark2/Pastel1` | `spatial_stats` 类别分解 |
| 热点显著性 | `hotspot_overlay` | `fill` + rule-based | GeoDa LISA | diverging `RdBu` | `hotspot_analysis` |
| 栅格面 | `raster_surface` | `raster` | QGIS paletted | `Viridis/Inferno/Plasma` | `local_raster` |

数值分级：`quantiles` / `equal_interval` / `natural_breaks`（Jenks DP）+
`std_dev` **(新增，QGIS 均值±0.5 SD)** + `head_tail` **(新增，Jiang 2013 重尾)**，
统一由 `CartographyService.classify` 计算；调色板扩充含 `Oranges/Purples/RdYlGn/RdBu/Set1/Set2/Dark2/Pastel1/Inferno/Plasma`（ColorBrewer 与感知均匀色系），`validate_model_library()` 断言跨引用完整性。

`flow_od_arc`（MapLibre line）、`extrusion_3d`（MapLibre fill-extrusion）与
`isoline_contour`（MapLibre line/fill）在当前模型目录中均标记为 `native`；
deck.gl / GeoDa 类型是框架对照，运行态以 `model_library.py` 的声明为准。

## 11. 性能

- Recipe/ProductTemplate 注册表：进程级 indexed dict，O(1) lookup；
- eligibility 消费 descriptor 派生 profile（零 FeatureCollection 全量扫描）；
- 组件/计划均为有界结构化 dict（fallback ≤ 记录数上限，evidence 转录有界）；
- 大 GeoJSON 仍走 ref + fetch-on-demand：产品组装工具按 ref 取数，不把
  FC 内联进 LLM payload / SSE / evidence。

## 11. 兼容性

- legacy `heatmap_data.radius` 仍被接受（归一化 + 警示），显式
  `radius_px`/`bandwidth_m` 优先；
- MapSpec `layout.components` 为可选键：旧 spec / 旧 session 无组件时行为
  完全不变（HUD chrome 照旧）；有组件时 MapSpecChrome 专职渲染并让位旧
  MapDecorations，避免双份；
- template ids / 工具名 / 既有 MapSpec session 全部兼容；导出请求参数 >
  spec 组件 > 内置默认的优先级保证旧导出调用不变。

## Pi 路径与规划链（#726 审计裁决）

Pi Agent Runtime 是聊天回合的**默认运行时**（`app/api/routes/chat.py`
`chat_stream`：`use_pi = await _ensure_pi_bridge_available(...)` 命中即进入
`pi_event_generator`；无可用 Pi worker 时 fail-closed 返回 503
`_pi_unavailable`，本路由**没有** ChatEngine 回退路径——Pi 原生承载自
ADR-0301/0305 起为产品默认，早期的 opt-in 环境开关已退役（`app/` 内零残留）。
Pi 回合**不经过** legacy 规划链（classify_followup →
should_plan → make_plan → CanonicalPlan → ToolCatalog schema 子集）。
Pi Agent Runtime 使用七个固定 native 前门、每轮动态激活的注册工具与
`webgis_execute` 长尾代理（ADR-0103）；schema 来自 live registry，扩展在
`session_start` / `before_agent_start` 投影激活面（ADR-0282）。
`webgis_map_intent` / `webgis_map_product`（statistics/report/network/
temporal 域）承担 GIS 侧的产品规划职责。

由此产生的架构事实：

- **CanonicalPlan / decision_log 仅是 legacy 路径的计划真相源**；Pi 会话没有
  CanonicalPlan；Pi 路径使用 SessionPlan 的 GIS 章节与能力进度，发射
  `session_plan_*` 事件（ADR-0076），不发射 legacy `plan_*` 事件。
- **制图质量闭环两条路径共享**：desired MapSpec 生命周期、runtime 观察、
  ACK、verdict 注入（`cartography_context` / `webgis_cartography_status`）在
  Pi 会话上同样成立——差异只在『回合级任务规划』这一层。
- SessionPlan 的有界上下文投影由 `chat/pi_turn_context.py` 装配；它与
  CanonicalPlan 分别服务各自的 host 路径。

## 资格→完成判据收敛（H01，2026-10-20）

> 代码：`planner.py`（finalize 契约）、`completion/contracts.py`、
> `hotpath_convergence/dispatch_reason_codes.py`、`chat/pi_*`。测试：
> `tests/unit/gis_harness/test_h01_*.py`、`tests/unit/test_pi_h01_*.py`。

master 此前的结构性断点：五态数据资格（`data_qualification`）与四层回退
档（`fallback_v3`）只在编译器证据侧（`workflow_compiler` 阶段 7/14），
finalize 热路径的 `workflow_contract` 不携带它们，`evaluate_completion_
contract` 读不到 ——「拒绝/降级」裁决与实际完成判据脱钩；fallback_tier
全仓无生产消费方。H01 收敛（全部加性）：

- **finalize 契约携带资格事实**：`planner._evaluate_workflow_contract`
  以与编译器同源的 `qualify_workflow_data_roles` / `resolve_fallback_tier`
  写入 `workflow_contract["data_qualifications"]`（五态 + reason_codes，
  ≤16 角色）与 `["fallback_tier"]`。
- **完成判据消费**：blocked 资格（未被声明允许的降级覆盖 —— recipe
  fallback `blocks=False` 的 FallbackDecision 视为已覆盖）→ data 维
  False + `BLOCKED_BY_DATA`（reason `data_qualification_blocked`，与
  fallback_v3 blocked_reasons 同词）；`fallback_tier ∈ {degraded, minimal}`
  → READY 封顶 `READY_WITH_WARNINGS`（`fallback_tier:<tier>` 披露义务）。
- **任务语义存续守卫**（K4）：`TASK_SEMANTIC_FAMILY_GUARDS`（首条：
  `analytical_density` ✕ `visual_density`）——受保护分析任务由纯视觉族
  交付 → `F_TASK_SEMANTIC_DOWNGRADED` → `BLOCKED_BY_METHOD`。intent 层
  的 `_HINT_PROTECTED_TASKS` 护栏（hint 不可降级）在完成层有了对偶。
- **跨层机器码单一事实源**：`dispatch_reason_codes`（registry/dispatch
  码常量 + `ERROR_CLASS_BY_CODE` envelope 映射 + `TURN_DROP_PARITY`
  turn↔dispatch 对照），一致性守卫测试钉住词表漂移。
- **权限先验披露**：`PiToolSpecV1.required_permission`（条件序列化）+
  `qualify_surface` 阳性缺席逐出（`permission_not_granted`）；
  `granted_permissions` 是 `credentials_present` 纯派生键，等价 digest
  剔除以保 planner/dispatch parity。
- **turn 面逐出披露**：`[工具面资格]` 有界段（≤6 条/≤900 字符/
  `PI_SURFACE_DISCLOSURE` 杀开关）。
- **结果契约修复**：`resultAbi.evidence` 投影生产者真实键
  （capability id / plan_id 不再丢失）；权威错误码确定性分类
  （新增 `provider_unavailable` class）；桥内 not-found/tier-3 拒绝带
  机器码。

场景工厂：21 类任务场景（展示/统计/密度/分母/热点/服务区/POI 丢失/
字段缺失/空数据/少点/CRS/单位/凭据/网络/ref 失效/权限/schema 改版/
恢复/重复/parity）+ 5 组 metamorphic，全经生产函数可重放。

## V4 — Autonomous Spatial Reasoning & Execution Runtime（ADR-0104）

> 状态：已实现（2026-09，`feat/gis-harness-autonomous-runtime-v4`）。
> 审计基线：`.agent-work/harness-v4/01..08`（只读审计，master@16d1c70）。

V4 在既有契约（Recipe/WorkflowProfile、ToolDescriptor、ArtifactContract、
18 阶段链常量）之上，把生产运行时从「每轮从自然语言重推导 + 整体重验」
升级为**状态驱动、可恢复、可观测**的执行面：

### WorkflowInstance（运行态状态机）

- `app/services/gis_harness/workflow_instance.py`：从章节事实纯派生的
  实例块（`gis_chapter["workflow_instance"]`，additive 单键）。单调
  `state_revision`、canonical `state_fingerprint`、逐阶段证据版本
  （staleness = 指纹失配）、有界转移记录。
- 事件维度化（data/algorithm/parameter/style/output）：style-only 突变
  只推进呈现面，科学阶段零触碰；数据到位自动重算科学契约（解除方向
  回写 `workflow_contract`——同一纯评估器；恶化方向只披露）。
- `rows_fingerprint` V2：`resolved_algorithm` + params 哈希可见 —— 参数
  编辑不再被终验去重门漏过。
- 开关：`GIS_WORKFLOW_INSTANCE=0`。

### SpatialGoalGraph（方法学骨架）

- `app/services/gis_harness/goal_graph.py`：goal/acquire/inspect/validate/
  transform/analyze/aggregate/model/compare/verify/cartography/observe/
  deliver/disclose 十四类节点的确定性展开（零 LLM），typed 依赖边，
  可 diff / 可序列化 / 有界（≤48 节点）。
- 成都小学公平性类目标：分母获取 + 人均归一化以 BLOCKED 科学节点显性
  出现在图上（红线可见，不藏文案）。
- `validate_candidate_graph`：LLM 建议图由确定性 validator 收敛
  （词表/规模/环/capability 对账）。

### 数据画像 → 算法裁决（打通 deferred seam）

- `DatasetProfile.to_resolver_profile` 为唯一适配器，emit 完整事实词表
  （geometry/CRS class/feature count/字段/null/bands/temporal）；V3 画像
  经 `from_profile_v3` 接入。
- `RefDescriptor.crs`（additive）：descriptor 驱动的 finalize 路径上
  projected-CRS 硬门复活；precondition 缺事实 = deferred-PASS（不虚构
  违反）；运行期重裁决由 `workflow_engine` 消费事实
  （`GIS_RUNTIME_PROFILE_GATES=0` 关停）。
- 插值族：事实投影（点数/度量/CRS/趋势）驱动候选与 hint —— 事实胜过
  文本点名，硬门最终裁决；backend 选择在计划期以纯函数记录。

### Tool Retrieval V4

- `tool_surface_v3` 之上的确定性 rerank：phase / artifact 语义类型 /
  CRS 语义 / scale 档 / 延迟内存档 / deterministic / 近期失败降权 /
  fallback 补位 / 续跑加成 —— 全部可解释（score_components）。
- 词法索引键入完整 descriptor 指纹；`ToolSelectionContext` 三个可选
  证据面（artifact 类型 / 近期结果 / 续跑工具）在生产装配点接入。
- 语料 3,028 条（`app/evaluation/retrieval_corpus.py`）+ 离线门：
  recall@10 ≥0.98、tier-3 泄漏 = 0、schema 字节预算内。
- 开关：`GIS_TOOL_RETRIEVAL_V4=0`（证据门：无上下文证据时与 V3 逐位一致）。

### Context Memory Runtime V4

- `app/services/chat/context_policy.py`：把 `GisBudgetAdvisor` 的建议
  **执行**化（KEEP pin / CONDENSE / OFFLOAD_REF / SUMMARIZE /
  DROP_OLDEST / RELOAD_REF），装配期生效；安全事实 pin 不再被折叠丢失。
- ref 驱逐落盘 + ref_resolver 持久回退（reload 有来源）；溢出一次
  确定性 re-trim 重试；未配置窗口时如实报 unknown（不再恒报 over_budget）。
- 开关：`GIS_CONTEXT_POLICY=0`。

### Specialist Subagent Team

- 角色注册表扩至 9 个专家角色（含 spatial_scientist / algorithm_reviewer /
  map_observer / result_verifier / doc_crosschecker），每个声明工具
  allowlist / mutation policy / 轮数与工具调用与 heavy 预算 / 墙钟预算 /
  model role / expected_outputs / failure_behavior。
- `spawn_subagent` 暴露 `role`（未知角色 fail-closed）；有界并行 spawn
  （≤2 并发）+ 父预算汇总 + 部分失败如实 PARTIAL。
- 角色约束只能收窄调用方权限（既有 intersection 语义不变）。

### Map Observation / Verification 闭环强化

- `chart_required` 并入 required 槽面：期望态（组件缺失）+ 观察态
  （渲染缺失）+ 修复通道三面覆盖。
- 完成期审计：地图模型兼容性复核（`F_MAP_MODEL_MISMATCH`）、全透明
  结果层结构代理（`F_LAYER_TRANSPARENT`，诚实标注非像素验证）、
  zoom 形态 viewport 服务端近似 bbox（extent 检查不再失明）。
- 不确定性披露维要求正证据（`chapter["uncertainty_disclosures"]`）；
  `task_complete` 布尔 = 裁决 ∈ READY* 且 final_map ∈ verified*
  —— BLOCKED_* 不再以 disclosure-only 冒充完成。

### 18 阶段证据链 + 评测

- 发射点 5/18 → 18/18（planner/dispatch/finalizer/observation/settle 全
  缝接入；emit-once 去重；无 turn 上下文 = 诚实不发射）。
- 链持久化：会话 JSONL（`trace_store`，≤64 turn/会话，
  `GIS_TRACE_PERSIST=0` 关停）→ `chain_gate`（≥0.95，N/A 阶段显式
  披露，缺发射绝不伪装）。
- Runtime 语料（诚实构成，review R3）：两层 —— (a) 情境索引 plan-身份
  回归：24 人审定情境 × 语义族 × scope × zh/en × 句式 = 3,456 条案例
  （144 个唯一查询 × 情境标签；情境期望码是回归套件的可追溯索引，
  plan 契约随标签不变由测试钉住）；(b) 真实执行层：5 个派发可观察
  情境 × 家族 × 数据规模 = 60 条案例经 `simulate_agent_loop` 真实派发
  断言。126 个 ≥2-turn 复合 E2E 场景定义（确定性 turn 脚本记录）；
  组合确定性语料 ≥23K。

### 兼容性红线（V4 全量）

- 冻结缝（ToolRegistry/CapabilityRegistry/AlgorithmRegistry/SessionPlan/
  MapSpec/ArtifactContract/ExecutionPlan）零破坏性变更；所有新运行面有
  显式开关且缺省保持旧行为的数据路径（事实缺席 = 诚实 unknown，不虚构）。
- `rows_fingerprint` 内容升级为一次性打破陈旧终验门（设计目的，ADR-0104
  兼容性节披露）；同输入同指纹契约由测试钉住。

## GIS Situation —— 情境 ≠ 聊天历史（ADR-0180）

Pi 每轮注入的上下文由两类本质不同的信息组成：

- **聊天历史**：已经发生的对话与工具往返（history budget/压缩管线管）；
- **情境（Situation）**：**此刻**空间世界的结构化状态 —— 有来源、有
  revision、可 diff、可查询。历史回答"说过什么"，情境回答"世界现在
  是什么样、上轮以来变了什么"。二者不可互相替代：历史压缩会丢细节，
  情境编译永远从权威 store 现读。

`app/services/gis_situation/`（方向 2）提供：

| 模块 | 职责 |
| --- | --- |
| `contract.py`/`facts.py` | `GISSituation` v1 严格契约：十 context 分区，每个事实 `SitFact{value,status,source,revision,ref}`；unknown/stale/unavailable 显式，绝不猜默认值；绝无 payload（ref-only） |
| `compiler.py` | 唯一生产编译器：固定扇出（单次 map_state 全量读）、descriptor-first、partial source 降级可归因、同 store 输入同输出 |
| `diff.py` | `diff_situation` 分组变更 + 复合 revision `(mutation, observation, interaction)` 字典序单调；会话快照只前进（迟到观察不能倒退） |
| `observation.py` | 轮间交互观察摄入：封闭 kind 词表、payload 白名单 + 512B 预算、内容寻重、client_generation 单调、32 条有界环 |
| `projection.py` | `[GIS 情境]` 有界投影（4096B cap + omitted/truncated 留痕、变更 `*` 标记、确定性、XML fence） |
| `queries.py`/`consistency.py` | 命名事实查询 API（role→ref/visible layers/scope/user locks/delivery/constraints）与一致性检查（observed vs desired、死选中、user-wins 冲突、verdict 指纹失配） |

生产接线：Pi 分支的 env_block 位（`chat.py` →
`build_situation_turn_context`）默认由本投影接管；
`GIS_SITUATION_CONTEXT=0` 或任何异常 → 逐字节回落 legacy
`[环境感知]` 文本块（fail-open，turn 永不因情境失败而失败）。
与其他上下文面的分工：V6 三层块（node/workflow/map-situation 摘要）与
`[CARTOGRAPHY_VERDICT]` 保持不变（互斥补位，不双注同一事实）；
`webgis_world_state` 工具仍是 agent **主动拉取**的读模型 —— 情境是
harness **每轮推送**的感知层，二者共享同一批权威 store。
观测：`python scripts/situation_inspect.py <session_id> [--json]`
（authoritative facts / stale / omitted / conflicts / 投影预算）；
契约 schema 由 `--dump-schema` 刷新并受测试守护。

## GIS Spatial Reasoning Memory（方向 9，ADR-0255）

跨会话/会话/用户三作用域的 **GIS 世界事实记忆**（与 ADR-0069 项目制图先验互补）：

- 包：`app/services/gis_memory/`（contract / sanitizer / policy / store /
  retrieval / projection / pending / harvest / queries / eval）；
- 表：`gis_spatial_memories`（迁移 0080；org_id + scoped_query 参与租户过滤）；
- 写入：evidence-gated fail-closed（closed-vocab 证据源矩阵 + 置信度门槛 +
  TTL 自动解析）；项目制图偏好**路由到 ADR-0069 账本**，不建第二套；
- 矛盾：语义指纹不同 → supersede 链（用户纠正必胜）；dataset 版本推进 →
  语义/角色记忆自动失效；
- 检索：六级必过滤 + 有界 top-k + 逐条理由（`[GIS_MEMORY]` 块 ≤1100 字符，
  在 `_build_cartography_turn_context` 尾部拼接，先验而非证据纪律同
  [CARTOGRAPHY_MEMORY]）；
- 生产缝：`webgis_map_intent` scope 记忆兜底（fresh 优先 + hint 披露）、
  dispatch 失败缝 provider_failure 候选（pending 缓冲，热路径零 SQL）、
  turn 端 `harvest_spatial_memory` 收割 + GC（sweep + 作用域预算）；
- 评估：32 场景 × 7 类轨迹（`eval.run_corpus`），
  `score = 3×useful − 4×wrong − 4×stale`，wrong/stale 一票否决。

## 空间语义与量纲可信契约（GOAL 01，ADR-0279）

一次数据 × 范围 × 操作的**实例级**空间语义绑定 —— 回答"这次计算在哪个
CRS 里做、参数单位是什么、分母口径是什么、依据是什么"，贯穿工具执行、
ref 证据与 MapSpec 单位链路。

- 包：`app/services/gis_harness/spatial_semantics/`（vocabulary / contract /
  units / inspect_semantics / resolve / validate / preflight / tool_gate）；
- 契约：`SpatialSemanticContract` v1（bounded + versioned + to_dict/from_dict
  fail-closed；词表越界构造失败）—— crs_source 四态（declared/source/
  assumed/rfc7946_default，复用 #1868 spatial_receipt 词表）+ unknown；
- 统一 preflight：`build_spatial_preflight` = inspect（descriptor 级，采样
  ≤200）→ resolve（UTM 单带/极区/测地 + 3857 闭式反算失真估计 + 跨 AM
  环绕选带）→ validate（五态判定 + SSC_* 理由码（20 个） + 修复建议分级）；
- 判定词表：pass / pass_with_disclosure / degraded_with_disclosure /
  requires_clarification / blocked / not_evaluated；
- 工具消费（M4）：buffer_analysis / spatial_join / spatial_aggregate /
  zonal_stats 入口过 `preflight_tool_input` —— blocked/requires_clarification
  → typed error（`spatial_semantics:` 前缀，绝不改写成成功）；pass/degraded
  → `spatial_semantics` 证据块并入响应（含 working_crs/distance_m/
  density_unit/reason_codes）；
- 未知不猜（核心不变量）：未声明 CRS 且坐标非度样（投影样量级）→
  blocked + declare_crs 建议，**绝不默认 4326**；未声明度样 → RFC 7946 §4
  规范缺省 + 披露（这不是猜测，是规范）；GCJ-02/BD-09 未声明 → 中国
  AOI 下非阻塞警示（未声明数据不自动归一）；
- 单位科学：距离 m/km 词表 + 换算链记账；密度口径合成（个/km²）经
  spatial_aggregate → create_thematic_map(unit) → legend_spec.unit → 前端
  graduated 图例显示（与 floating-legend/colorbar 同口径）；
- Agent 发现面：`inspect_spatial_semantics`（tier 1 只读）—— 执行度量
  敏感工具前先检视 CRS/单位/口径。

权威边界：CRS 分类在 crs_safety、字段量纲在 measurement、算法要求在
MethodUseContract、偏移帧数学在 utils/coord_transform —— 本契约组合它们，
不复制。

## Typed Analysis Artifact Envelope v2 与混合方法链（ADR-0284，2026-11-06）

> 代码：`app/services/gis_harness/analysis_workflows/`（envelope_facts /
> semantic_gate / product_gate / discovery 新模块 + 既有七模块 additive 扩展）。
> 测试：`tests/unit/gis_harness/analysis_workflows/` 契约与回归用例 + G05 F29 场景族。

在 goal-02 AnalysisWorkflowContract v1 之上的四个增量：

1. **Envelope v2（实测类型化产物）**：阶段产物封套携带**实测**事实——
   geometry_types / extent（有界扫描 ≤2000 特征）、result_semantics（取自
   ADR-0279 证据块的 working_crs/density_unit 等口径）、raster（nodata/
   resolution/valid_pixel_coverage）、aggregation_basis（聚合基数词表）、
   owner_session_id。缺省=未知，绝不虚填；`units` 仍是声明参数单位（实测
   口径在 result_semantics，不混淆）。
2. **typed 衔接门**：`semantic_contract`（param→geometry_kind/crs_class）
   当前在执行期核验水合载荷与上游 envelope 的 geometry_kind（Multi* 折叠/network→line 归一；crs_class 由工具级 preflight 裁决）；
   plan 期用 binding.qualifier 画像事实前置裁决（事实在且冲突 → typed
   blocked；缺失 → 披露不阻断——权威仍在工具级 preflight，本门是纵深防御）。
3. **三条混合方法链**：`raster_zonal_summary`（链②：raster 角色 ref 直通
   不水合 + zonal 逐 zone valid_pixel_coverage + optional resample 剔除后
   确定性回接）与 `network_proximity`（链③：真 Dijkstra 最近设施→区均
   网络成本=Σtotal_cost/count 均值语义）；admin 族 per-capita 分母字段从
   qualifier.field 解析（缺列 plan 期 typed skipped）；grid_rate 改显式
   分母真率（人口/设施负荷）；service_accessibility 族默认剔除脱离路网
   设施的 5m 占位面（计数进 stats，部分失败显性化）。
4. **状态闭环与产品最终门**：stale 态获得赋值路径（指纹实测漂移的
   satisfied 步骤）；science_validation（G02 终局门投影）进运行态状态机；
   `product_gate` 使 webgis_map_product 拒绝把非 satisfied run / 科学
   blocked 的工作流产物 ref 当成品层（检查显式 `primary_ref` / `overlay_refs`；
   `layer_ids` 引入的既有图层不在此门管辖内，`GIS_AWF_PRODUCT_GATE=0` bit 级
   回退）；plan 附预算估计（descriptor 行数画像超限 → typed 指引分块/
   降采样）与 blocked_next_steps 结构化下一步（封闭 action 词表）。

发现面：`analysis_workflows.discovery.family_catalog()`（awf.discovery.v1）
机读族目录——步骤/科学前置/单位合同/可制图性/资源画像/角色需求，零 IO
纯投影（不把 200 个工具 schema 灌入 Pi）。

## GIS 科学方法实验引擎（method-experiment，ADR-0300，2026-11-25）

> 代码：`app/services/gis_harness/method_experiment/`（cards/metrics/
> protocol/plan/runner/state/evaluate/service）+ `app/tools/science_eval_primitives.py`
> + `app/tools/method_experiment_tools.py` + `app/api/routes/method_experiment.py`。
> 测试：`tests/unit/gis_harness/method_experiment/`。

回答「同一空间问题的多个合理科学方法/参数组合，如何被公平、可复现地
执行、评价、解释与采纳」：

- **科学方法卡（WP1）**：五族（插值/密度/聚类/网络可达/空间自相关）的
  候选空间——参数角色（strong/tunable/recommended/model_choice/derived）、
  有界网格、样本下限、局限、协议建议；全部引用既有
  Algorithm/Metric/Tool registry id（`validate_cards` 悬空 fatal）。
  顺带补缺：`spatial.cluster.kmeans/.dbscan` 描述符 + `spatial_clustering`
  能力（既有 cluster_narrated 实现首次入注册表）。
- **确定性计划（WP2）**：`MethodExperimentPlan` 候选×参数网格展开
  （声明序、每候选 ≤8 变体、全计划 ≤24 试验硬门、预算服务端钳制），
  typed 预检拒绝（MEXP_* 码）；协议 kind（cv/stability/conservation/
  scenario）决定指标语义——没有真值的族不产生 RMSE。
- **真实执行（WP3）**：每试验经共享 ToolDispatchService 调用候选声明的
  评价工具（三个新原语：`interpolation_block_cv` 全候选共享同一空间
  分块折分配、`density_edge_diagnostic` 守恒/边界外溢诊断、
  `cluster_stability` 多 seed/bootstrap ARI+轮廓+噪声）；试验内容 hash
  （输入+算法/参数+seed+协议）寻址复用；取消保留已完成前缀、pending
  可续跑；运行态单键 `method_experiment.v1:<id>` + 实验级分布式锁。
- **评价与采纳（WP4）**：可比组（同协议指纹+同指标）确定性排名；
  Pareto 非支配前沿（同 comparable_group 才联合，绝不跨组归一化）；
  证据推荐（指标+样本量+敏感性+局限）或诚实弃权；采纳 = 用户 decision
  receipt（记录不自动改图）。
- **同链工作台（WP5）**：`service.py` 是唯一服务实现——六工具
  `webgis_method_experiment_{inspect,plan,run,status,compare,adopt}` 与
  REST `/api/v1/method-experiment/sessions/{sid}/…` 共用（授权/契约/
  审计零分叉）；前端 `frontend/components/method-experiment/` 面板。
