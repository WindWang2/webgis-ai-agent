# DECISIONS — GOAL-20261129-02

## D1 与 G46 exploration views 的边界（去重裁决）

G46（#2169/#2285）持久的是**有界作者计划**（charts+conditions，≤32KB plan），匹配集活在
where-scope selection handle，输出是 MapSpec chart 组件——**从不物化数据集**。
本线持久的是**查询定义**（属性谓词 + 空间谓词 + 参数 + 源锚）并可**物化派生 ref**。
边界：不同表（`spatial_query_views`）、不同工具名（`webgis_query_view_*`）、不同 REST 前缀
（`/chat/sessions/{sid}/query-views`，与 view-history 同 family 路由风格）。
共享真相不复制：属性谓词求值 import `feature_pages.evaluate_where/_validate_ast`（同一闭语义）；
不复制 pagination/revision-guard/稳定 id 链。

## D2 空间谓词落在自有 contract，不扩 feature_pages `_LEAF_OPS`

`feature_pages` AST 是 REST `/layers/data`、selection handles、G46 三方共同真相；
原地扩词表会波及三消费者与既有 bounds 语义。裁决：`spatial_query_views.contract` 定义
独立空间谓词段 `spatial: {kind: within|intersects|touches|distance_within, geometry, distance_m?, crs}`，
属性段仍是 feature_pages 校验过的 AST（复用 `_validate_ast`）。执行时两段求值，
属性语义与 `evaluate_where` **逐算子一致**（metamorphic 测试对拍钉住）。

## D3 执行宇宙 = session refs（fabric 是上游供给，不是第二执行面）

查询源钉为 session ref（+content_revision 锚）。fabric 远程源经既有
`data_fabric.materialization_service` 物化为 `data-fabric` 前缀 session ref 后进入本线查询——
federation/pushdown 不复制。fabric `QuerySpecV2` 空间谓词是远程源真相，本线不重写。
`source.dataset_id` 直连变体 v1 不做（诚实记录 eligibility receipt `unsupported_source_kind`），
预算转到本线核心（精确空间语义 + 持久化 + 双入口）。

## D4 距离与 CRS 的诚实口径

- `within/intersects/touches`：EPSG:4326 平面 lon/lat 语义（shapely 精确），receipt 披露
  `planar_lonlat_semantics=true`（极区/反经线边界按平面语义，如实披露）。
- `distance_within`：必须米 + 显式 CRS。实现：pyproj 变换到查询自动选定的 UTM 带
  （`EPSG:326xx/327xx`，按查询几何质心经度），平面距离 shapely 精确；receipt 披露
  `evaluated_crs` 与变换事实。拒绝无 CRS 的裸米数（fail closed）。
- bbox 仅作预筛（envelope 相交，保守超集），reason_codes 披露 `bbox_prefilter`，
  绝不冒充 exact。

## D5 重计算走 durable jobs；预览走有界进程内扫描（循 feature_pages 先例）

CODE_REVIEW V2 红线 1（>500ms 空间运算不得在路由进程内直接执行）+ feature_pages 先例
（有界扫描预算 `WINDOW_SCAN_BUDGET=10_000`/请求，asyncio.to_thread）折中：
- preview/page/count：有界扫描（预算与 feature_pages 同阶），进程内 to_thread；
- materialize/refresh（可能全扫 + 大载荷写）：**R1 复核后最终裁决** —— v1
  走 registry 线程池有界执行（asyncio.to_thread，非路由进程事件循环；
  250k 要素帽 + 会话字节帽；循 feature_pages TOTAL_EXACT_LIMIT 先例），
  并以 session_lock_registry 单飞锁收敛并发；durable-job 包装列为后续
  增强（ADR-0309「违背/张力」如实记录）。

## D6 物化 = 新 ref + artifact 台账 + lineage 溯源；源永不改写

materialize：结果 FC 经 `session_data_manager.store(session_id, data, prefix="sqv")` 落新 ref；
`artifact_registry.register_artifact` + `dataset_semantics.lineage_provenance_mint` 记溯源
（geocompute `_op_artifact_register` 模式）。同 (definition fingerprint + canonical params +
source ref + source revision) → 输出 content sha 相同 → 幂等返回既有 ref。
上限：要素数 ≤ `MAX_MATERIALIZED_FEATURES`（250k，对齐 TOTAL_EXACT_LIMIT）、
payload 字节帽，超限 typed `over_budget` 拒绝。

## D7 stale / diff / 切换

视图行存源锚（ref/revision/fingerprint）。刷新预览：以当前 revision 重跑查询（零突变），
与已物化 snapshot 按稳定 id 对比 → added/removed/changed（changed=属性+几何 digest）计数
（有界披露）。确认切换 = 新 revision 物化 + MapSpec 层 ref 指针更新（显式 CAS），
旧 snapshot ref 保留可复现。ref 被撤销/会话清理 → typed fail-closed（`source_unavailable`）。

## D8 地图呈现走 MapSpec CAS（唯一权威）

派生层经 `MapSpecLifecycleEngine.apply_mutation(UpsertLayerIntent)`（服务级，G46 apply 先例），
带 `expected_revision`；前端 HUD 由 `syncSpecLayersToStore` 镜像，显隐/透明度 CAS 免费。
层载 `legend_spec`（categorical，由实际物化字段值构建，类别帽）+ provenance 块
（definition fingerprint/源锚/计数/时间）—— CONTEXT.md「Derived Layer (Analysis-backed)」既有溯源约定。
未确认预览绝不落层。

## D9 ADR 编号与撞号修复

`docs/adr/` 最高 0306 已撞号 ×2（moving-object 与 project-package-exchange），
`test_adr_numbers_are_unique` 在 master 红（基线故障，BASELINE.md 记录）。
本线新 ADR 用 **0309**；撞号修复：`0306-project-package-exchange.md` → `0308-project-package-exchange.md`（0307 已被 #2298 pi-v170 ADR 占用），
本线 ADR 用 **0309**；单独 commit（最小根因修复，不关 guard）。
引用更新以 grep `ADR-0306` 实测为准（该撞号使两文件引用歧义，属共享故障）。

## D10 Pi 工具面走 registry + deferred 纪律

`register_spatial_query_view_tools(registry)` 进 `_TOOL_MODULES`；tier-2；`session_id` 注入
永不由 LLM 提供；不进 `NATIVE_TOOL_NAMES`（长尾走 `webgis_execute` 既有通道）；
新增 capability_id 必须同时入 CapabilityRegistry（strict manifest gate 红线）。
工具域关键词进 `tool_catalog.DOMAIN_KEYWORDS` 的 **dataset** 域
（R1 P3 同步：实际接线用 dataset 域 —— 与工具 `domains=["dataset","mapspec"]`
一致，不新建域名）。

## D11 模板 = definition 工厂，非第二模型器

3 模板（属性+空间交集 / 区内同类实体参数筛选 / 时间区间+空间范围）= typed params
实例化同一 `QueryDefinition`（同 compile/fingerprint 链），显式参数、默认值；
模板实例与手写定义 fingerprint 可等价（测试钉住）。

## D12 依赖与并行线

不升 vendor/pi gitlink（01 线 ownership）；不改 Data Fabric federation / linked_exploration /
project refresh / workflow modeler / MapSpec 核心 / cartography acceptance / raster cube / network
内核；共享文件（`app/tools/__init__.py`、`app/main.py`、manifest/catalog、i18n、`_TOOL_MODULES`）
只做最小加性接线。
