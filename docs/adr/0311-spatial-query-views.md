# 0311. 可复用空间查询视图：持久定义、精确空间谓词与派生图层（spatial_query_views 域）

**Date:** 2026-11-30
**Status:** 已实现（2026-12-03 状态回填）
**落地证据:** ADR + 台账（675fbb4ec）经 PR #2303（goal-spatial-query-views-20261129）合入 master；实现域 `app/services/spatial_query_views/`（contract/execute/materialize）在库。
**Branch:** `zcode/goal-spatial-query-views-20261129-20261129T140039Z`
**Baselines:** master `5c3d95a4f` · ADR-0047（feature_pages 浏览半边契约）· ADR-0138（G24 selection handles）· G46 exploration_views 行形态（#2285）· ADR-0052（durable jobs）· ADR-0082（artifact registry）· CONTEXT.md「Derived Layer (Analysis-backed)」溯源约定

## Context

master 已有：会话 ref 的有界分页读面（`feature_pages`：typed 属性谓词 AST、
bbox 粗滤、cursor、revision guard）；G46 持久**作者计划**（charts+conditions，
匹配集活在 selection handle，从不物化数据集）；data_fabric 远程源空间谓词
与 pushdown 分级（`QuerySpecV2`）；selection handles 物化（帽 10k）；
geocompute 节点物化与 lineage 溯源。但「当前临时筛选」无法被**保存、参数化、
复用、跨源版本重放并物化为可计算的派生数据**——用户与 Agent 都只能反复
手输临时 where。

## Decision

1. **新域包** `app/services/spatial_query_views/`（contract/execute/
   spatial_eval/store/materialize/templates）：属性谓词**复用**
   `feature_pages` 闭词表 AST（绑定后送回唯一真相复验，逐算子对拍测试
   钉住同语义）；空间谓词是本线新增封闭子集
   `within | intersects | touches | distance_within`。
2. **距离诚实口径**：`distance_within` 必须米 + `crs="utm_auto"`（显式
   UTM 投影平面距离，pyproj 变换，receipt 披露带号）；拒绝裸度数。
   `within/intersects/touches` 为 EPSG:4326 平面 lon/lat 语义（与 PostGIS
   `geometry` 同口径），反经线按平面语义（编译面披露
   `antimeridian_planar_semantics`，跨线谓词由调用方拆分 MultiPolygon）。
   bbox 只作预筛（保守超集披露，绝不冒充 exact）。
3. **参数化**：定义内任意叶标量位可占位 `{"$param": name}`；typed 参数表
   （number/string/number_list/string_list，默认/范围/choices）；模板指纹
   （默认绑定）与实例指纹分离。
4. **持久化**：单表 `spatial_query_views`（G46 行形态：uuid PK、revision
   CAS、有界行内 JSON、源锚冗余列）。保存时源锚钉 live content_revision
   （无锚 typed fail-closed）；源前进 → `stale`（先 preview 差异，显式
   `confirm_stale` 才切换），旧 snapshot ref 永不变。
5. **物化**：新 `sqv` 前缀 ref（源永不改写）；同（定义+参数+源版本）→
   content sha 幂等复用；per-session 单飞锁（SessionLockRegistry）串行化
   并发物化；artifact 台账 + lineage 溯源 additive 不阻断。要素帽 250k
   （= TOTAL_EXACT_LIMIT），字节帽走会话存储预算。
6. **双入口单真相**：Pi 工具族（`webgis_query_view_*` 9 工具，capability
   `spatial_query_views` + 算法绑定）与 REST（`/chat/sessions/{sid}/
   query-views*`，require_owned_session）走同一 service 面；上图 =
   MapSpec `UpsertLayerIntent` CAS——user 路径强制 `expected_revision`，
   agent 路径由 dispatch 门面铸身份；未确认预览绝不落层。派生层携带
   provenance（定义指纹/源锚/计数）与条件说明（legend/标题合法来源提示）。
7. **模板 = definition 工厂**：3 模板（属性+空间交集 / 区内同类实体参数
   筛选 / 时间区间+空间范围）实例化同一 QueryDefinition（同
   fingerprint/资格面/execute 面），不建第二模型器。
8. **执行宇宙 = session refs**：fabric 远程源经既有物化链落 ref 后进入
   本面；federation/pushdown 不复制（远程源空间谓词真相仍在 data_fabric）。

## Consequences

- 「临时筛选」升级为可持久、可参数化、可跨源版本重放、可物化成图的分析
  视图；结果 ref 可被后续 GIS 工具/统计/导出消费。
- 无效要素几何单列 `invalid_geometry` 计数（绝不静默跳过）；`total_matching`
  仅在可证时非 null；扫描/预筛/属性/空间拒绝全计数披露。
- v1 明确不做：fabric 源直连（`source.dataset_id` 变体）、materialize 的
  durable-job 包装（现走 registry 线程池有界执行，250k 帽；>帽必须分批）、
  谓词级增量缓存（依赖源版本指纹的派生缓存留待有真实重复查询负载后评估）。

## 违背/张力

- 「重计算走 worker」（规范 §22「什么算重操作由调用方决定」）：materialize
  在 registry 线程池执行（asyncio.to_thread，非路由进程事件循环），循
  feature_pages 250k 全扫先例；durable-job 化列为后续增强。
