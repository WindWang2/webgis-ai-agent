# RECON — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

勘察进行中（WP0，2026-11-30T18:2xZ）。本文件记录主 Agent 亲验 + 子代理回报（标注来源）。

## 1. 权威数据面（主 Agent 亲验，file:line 实证）

### 1.1 后端 feature pages（`app/api/routes/layer.py`）

- `GET /layers/data/{ref_id}/features` — `layer.py:130-280+`：
  - 参数：`session_id`（Query，鉴权 `require_owned_session`）、`limit ≤1000`、`cursor`（opaque ≤512）、`bbox='w,s,e,n'`、`fields` CSV 投影、`v`=content_revision guard（不匹配 → 409 `{error:'revision_conflict', current_revision}`）、`order='<field>'/'-<field>'` 单字段（缺失值恒最后）、`where`=typed 谓词 AST JSON（allowlist 校验）。
  - 响应：FeatureCollection + `pagination{next_cursor,has_more,limit,returned,scanned,truncated,is_complete}`、`revision`、`feature_count`、`total_matching`（可证才给）、`reason_codes[]`、`id_mode: native|positional|mixed`、`duplicate_id_count`。
  - 实现：`app/services/feature_pages.py`（774 行）— `page_features`/`count_matching`/`id_mode_of`/`sorted_permutation_cached`（派生缓存 `_derived_cached` key=(ref,revision,digest)）/`resolve_feature_stable_id`/`evaluate_where`。TOCTOU 收口：响应 revision=取数前快照。
  - 服务层走 `get_ref_data_shared`（Redis 共享读 + to_thread 解析 + per-ref 单飞，非热路径整包解析）。
- `GET /layers/data/{ref_id}/aggregate` — `layer.py:288`：groupBy + count/sum/mean/min/max + `null_key_count`/`non_numeric_count`/`total_matching`/`is_complete`/`truncated`。
- `GET /layers/data/{ref_id}/feature/{feature_id}` — `layer.py:451`：单要素读取。
- `GET /layers/descriptor/{ref_id}` — `layer.py:893-970`：`feature_count`、`geometry_types`、`bbox`、`mvt_capable`、`raster_capable`、`estimated_bytes`、`filterable_fields`（≤100 键）、**`field_schema`**（`{field:{type:number|boolean|string, null_count, min?, max?, sampleValues≤5}}`）、`field_schema_complete`（False=100 键截断）、`content_revision`、`crs`。store 时单趟遍历产出（`app/schemas/ref_descriptor.py:175 collect_field_schema`），V3 预计算 + fallback。
- G24/P3 selection handles — `app/api/routes/selection_handles.py:1-8`：`POST /layers/data/{ref_id}/selection`（scope+revision guard）、`GET …/selection/{handle}`（count/completeness/revision）、`GET …/selection/{handle}/features`（稳定序分页）、`POST …/materialize`（物化成会话 ref）、`DELETE`。

### 1.2 前端数据面（主 Agent 亲验）

- `frontend/lib/data-plane/paged-features.ts`：
  - `fetchFeaturePage`（L117-164）→ `/layers/data/{ref}/features`；`PagedRevisionConflict`（409→currentRevision）；`idMode/duplicateIdCount/totalMatching/truncated/reasonCodes` 全透传。
  - `FilterAst`（L57-64）：`eq|ne|in|between|gte|gt|lte|lt|contains|startswith` + `and|or|not` 组合 —— **typed 筛选 AST 后端已支持**。
  - `fetchLayerAggregate`（L213-254）、`iterateAllFeatures`（有界收集 maxFeatures=50k/maxPages）、`fetchCatalogFeaturePage`。
- `frontend/lib/map-components/paged-table-data.ts`：`usePagedLayerTable`（L112-265）—— 200/页、300ms 搜索去抖、AbortController 作废、429 单次退避、409 conflict+reload、bbox 值键身份、temporal window 合成（`mergeWhereAst`）、idField 推导（native/positional）。
- `frontend/lib/map-components/table-panel.tsx`（835 行，MapSpec `table_panel` 渲染器）：
  - `PagedTableBody`（L100-425）：MVT 层服务端分页体 —— 排序/搜索/视口窗口全下推；typed 错误横幅（stale/conflict/rate/forbidden/notfound/network）；`useSelectionHandleTable`（G24/P4 选中集视图分页）；positional-id/重复 id 披露；`emitTableSelectionChanged` IR 上行（ADR-0285 D2）。
  - inline 体（L427-828）：≤5000 全量内存本地排序/过滤/视口行过滤；chart filter_field 类别联动。
- `frontend/lib/selection/selection-store.ts`：单真相 SelectionContext；`selected_ids≤50`、`handle/handle_count/handle_count_exact`（服务端权威选择集）、`id_field`、`predicate(in|bbox)`、epoch 会话守卫、`getSelectionIdFilterExpression`（`['in',['to-string',['id']],…]`）。
- `frontend/lib/layers/feature-id.ts`：`FEATURE_ID_KEYS=['_wfid','id','OBJECTID','fid','FID','osm_id','@id','featureId','feature_id']`（G14 `_wfid` 最优先）；`resolveFeatureId/resolveFeatureIdField`；'$id'=顶层 id。

### 1.3 现状缺口（对照任务书，主 Agent 亲验）

- 停靠区 `frontend/components/table/attribute-table-panel.tsx`（306 行）**完全没有接入上述权威面**：
  - 数据 = `layer.source.features` 内联（无则空+mvtNote）；前 50 行猜列、≤40 列；`Number(cellText)` 排序（文本 ID 被当数字、稳定 tie-break 缺失）；本地 haystack 过滤；单选（无多选/无 handle/无跨页选择）。
  - 与 map-components table-panel 的权威分页体并存但互不相通 —— 停靠属性表是缺口主体。
- 字段 schema 有 `type/null_count/min/max/samples`，但**无 unit/alias/semantic role/editable/domain**（G44 field contracts 是否补充待子代理回报）。
- 无表内编辑/批量改值/字段计算入口（G14/G32/G19 前端入口形态待子代理回报）。
- 无字段详情统计/质量抽屉（aggregate 端点已有，UI 未接）。

## 2. 前端全景（子代理 A 回报 + 主 Agent 复核，2026-11-30T18:3xZ）

- 停靠面板体系：`panel-dock.tsx` StaticDockPanel；`STATIC_DOCK_PANELS={'attribute-table','agent-run'}`（`lib/store/slices/dockSlice.ts:30`）；`attributeTableLayerId` 绑定在 dockSlice。
- selection-store 是**无依赖纯模块**（非 Zustand）：`SelectionContext`（source/kind/layer_id/artifact_ref/selected_ids≤50/selected_categories≤20/filter_field/id_field/predicate(in|bbox)/handle+handle_count（G24 服务端权威集）/bbox/properties≤8/revision）；generation+epoch 双轨，异步发布跨 await 核对；`resetSelectionStore` 会话切换。无 per-feature source version（G24 handle 服务端承载）。
- 发布方：地图点选 `use-feature-selection.ts:114-123`（shift 多选合并）、框选 `map-panel.tsx:1647-1655`（截断→bbox 谓词）、表 `attribute-table-panel.tsx:156` + `table-panel.tsx:222,670`、chart `chart-panel.tsx:254`；消费方：`map-panel.tsx:345-398` selectionFilters（类别表达式与 id 表达式互斥）。
- MVT 权威拾取：`lib/edit/mvt-pick.ts` —— `candidateIdsFromHits`（渲染面候选≤5）→ `fetchAuthoritativeFeature`（`GET /layers/data/{ref}/feature/{id}`，404+纯数字→positional 重试带 `v` guard）→ `preciseFeatureHit` 精确命中。单要素回填 `ensureLayerData(targetId,'selection-detail',{featureId})`。
- G14 feature edit：`lib/api/feature-edit.ts`（preview/decide/undo/redo/editDataset/qualify/lineage/constraints/impact）；`lib/edit/layer-edit-bridge.ts submitEditOps`（preview→approve 两段一体的回执驱动 refresh+undo 栈+血缘）；UI `feature-edit-toolbar.tsx` + `feature-layer-editor.tsx`（788 行，几何编辑器）。**表内编辑不存在**（两个表都只读）。
- G32 proposals：`lib/api/feature-proposals.ts`（list/detail/diff/decide/resolutions/rebase/merge/withdraw/recovery/create；draft→…→merged 状态机+ConflictReport+MergeReceipt）；`lib/proposals/store.ts` + `feature-proposal-drawer.tsx`（471 行三方差异/裁决/批准/合并）。
- G19 field compute：`lib/api/field-compute.ts`（describe/createPlan/preview（generation 守卫）/execute（expected_fingerprint 绑定已见预览）/cancelPlan/discardPlan/getResult/projectResults/catalog）；UI `sidebar/data-preparation/field-compute-panel.tsx`（1196 行，挂 data-sources-tab）。
- query-views：`query-views-panel.tsx`（477 行）：保存（属性条件 8 op + 视口 bbox→within）、preview(limit10)、materialize（幂等+confirm_stale）、apply（**user CAS**：expected_mapspec_revision，缺 revision 报错不上图）、stale diff 黄标、删除 CAS。e2e j28。
- data delivery：`lib/api/data-delivery.ts` —— **`DeliveryScope` 已支持 `type:'full'|'ids'|'filter'`（ids+id_field/selection_matched_count/ids_truncated）**：属性表选择集可直接映射 ids scope。`delivery-dialog.tsx`（548 行）预览/损失确认/durable job/回执/认证下载。
- linked exploration：独立 condition-store（不替换 selection-store）；地图侧 `getExplorationFilterExpression` 与 selection AND 合成；`fetchSelectionFeatures`（G24 handle 分页）。
- i18n：60 ns 静态聚合；`table.json` 9 键（停靠属性表）；`mapTable.json`（paged.*）；next-intl createTranslator；key-completeness 测试兜底。
- 虚拟化：自研 `use-virtual-rows.ts`（81 行，行高 28/overscan 8/ResizeObserver/translateY），无 react-window。
- 关键既有测试：attribute-table-panel.test.tsx（空态/列头/行点击发布/搜索排序/高亮/100k 虚拟化）、table-panel*.test.tsx ×4、selection 测试族、mvt-pick.test、query-views-panel.test、field-compute.test、e2e j28。

## 3. 权威编辑/字段链（子代理 B/C 回报整合，2026-11-30T19:0xZ）

### 3.1 后端 feature_pages 补充（子代理 B）

- cursor：v1=自然序 `{"v":1,"i":idx}`、v2=排序序 `{"v":2,"o":order_digest,"i":idx}`；预算 `WINDOW_SCAN_BUDGET=10_000`、`ORDER_SCAN_LIMIT=500_000`、`TOTAL_EXACT_LIMIT=250_000`（超限 total_matching=None）。
- `fields` 投影上限 64；where 预算 JSON≤2048B/terms≤16/depth≤4/values≤64。
- FEATURE_ID_KEYS 后端链（feature_pages.py:73-81）= `('_wfid','id','OBJECTID','fid','osm_id','@id','featureId','feature_id')` —— **与前端链差一个 'FID'**（前端 feature-id.ts 多 'FID'）。既有不一致，本线不改链（改会跨线影响编辑身份），在 UI 披露层面无感。
- WFID 生成：`wf1-`+sha256(fingerprint:index)[:16]（feature_edit/identity.py:28-30），确定性物化。
- 数据源×权威读取：inline/upload/geojson ref → `/features` 契约内；MVT=显示通道（同一 ref）；PMTiles **无属性读通道**（metadata-only tile）；GeoParquet adapter 无属性分页（data-fabric catalog keyset 另族）；`ref:table-` 非空间表 **完全在 /features 契约外**（`columns` payload，无分页 route）——真实缺口候选。
- Pi 工具面：`layer_browse_tools`（webgis_layer_features_page 分页/typed 过滤）+ `selection_tools`（pick_detail/selection_inspect）已覆盖读面；G44 tools 已注册。

### 3.2 编辑/字段/权限（子代理 C）

- G14 route `app/api/routes/feature_edits.py`：preview L47 / decision L98（Idempotency-Key；approve→commit_plan；TTL 600s→410）/ undo L157 / redo L176 / history L195 / datasets+editable-copy+qualification+lineage / constraints+impact。
- G14 语义：`ATTRIBUTE_OPS={set_fields,rename_field}`、`STRUCTURAL_OPS={create,delete,replace_geometry,split,merge}`（contracts.py:60-73）；policy `confirm_all|allow_safe_attribute`；commit CAS（expected_content_revision+expected_fingerprint→409 stale_revision）；锁=分布式→进程内；G44 冷读复核内嵌；journal undo/redo 保真 + fingerprint 校验。
- G32：route 全生命周期 + audit 导出；状态机 draft→submitted→{changes_requested|approved|rejected|withdrawn}→merging→merged/recovery_required；上限 50 提案/会话、8 ops/提案、200 feature_ids；**提案拒绝 rename_field**（typed 拒绝指引走即时入口）；批量=单提案多 op。
- G19：route catalog/describe/plan/preview/execute(background→durable job)/cancel/result/project-results；IR `g19-ir-1` 预算 64 节点/深 12/8 列/50k 行；no-collision（FIELD_EXISTS/DUPLICATE_COLUMN/保留字段拒绝）；DIVISION_BY_ZERO（error_policy null|abort）；preview ≤50 行+`confirmation.params_fingerprint`；execute 幂等键=(session,plan,fingerprint)；取消=进程内+durable 桥；发布闸门+失败回滚 `_rollback_unpublished`；**结果写新 ref，原件不覆写**；单位 `units.py` 跨量纲 UNIT_INCOMPATIBLE。
- G44：合同字段 `field,type(string|number|integer|boolean|date|datetime),required,nullable,empty_string,enum(≤256),min/max±exclusive,min/max_length,label,description,unit,default,form_control`（field_contracts_schema.py:25-50）；**唯一含 unit/alias(label)/domain(enum)/nullability 的面**；binding 端点 `GET /sessions/{sid}/field-contracts/datasets/{ref}/binding`（field_contracts.py:96）；状态机 draft/active/retired/superseded；激活需 assessment completed+零违反；DB 行不可变+CAS；G14 commit/undo/redo 强制合同复核，rename 命中合同字段→`contract_rename_blocked`。
- 三字段类型权威口径不同（descriptor/profiler/G44）互不引用 —— adapter 合并策略见 DECISIONS。
- data profile：`POST /data-quality/profile`（data_quality.py:512）+ `DatasetProfiler.profile_session_ref`（shallow=descriptor 零扫描/deep=单趟）；FieldProfile 含 null_rate/unique_count(±cap)/mean/std/temporal_hint/unit_hint。
- 权限：`require_owned_session` dependency（metadata-only 404 不泄存在性）；匿名+owner_token 合法；`authorize_session_write`；只读源 `payload["read_only"]`（commit 期复核）→ 派生可编辑副本 `create_editable_copy`。
- MapSpec stale：G14 提交后 `RefreshDataRevisionIntent` 盖章（mutation_handlers.py:1727）+ WS `dataset_updated`；下游 artifact 依赖图 valid→stale（data_lifecycle/service.py:259）；**无逐 style 字段重绑器**（fail-open 表达式 + rename 三重防护）。
- durable jobs：`DurableJobStore`（analysis_tasks 表）+ Celery 提交 + `DELETE /tasks/jobs/{id}` 取消；G19 execute 已接线。

### 3.3 后端测试位置

feature pages：tests/unit/test_feature_pages.py、tests/test_layer_features_page.py、tests/test_layer_query_v2_http.py、tests/test_data_plane_boundaries.py、tests/unit/test_layer_browse_tools.py、tests/unit/test_selection_handles*.py。query views：tests/unit/test_spatial_query_views_*.py。G14/G32/G44/G19 与 profile 测试族位置见子代理报告（§9 原文）。

## 3. 排重结论（初步）

- **不重造**：feature pages 服务、typed where AST、selection handles、aggregate —— 全部复用。
- **本线真实增量**：
  1. 停靠属性表面板接入权威分页/字段 schema（复用 paged-features/descriptor，与 map-components 共享数据面 hook，不复制第二套）。
  2. AttributeTableSource 薄契约：descriptor+field_schema+field contracts 统一的字段语义（unit/alias/role/editable）+ 行数精确/估计披露 + 源版本绑定。
  3. 类型化排序/筛选 UI（操作符按列类型；nulls ordering 披露；tie-breaker=stable id 核实）。
  4. 表内编辑编排（G14/G32/G19 复用）+ 确认/冲突/回滚 UI。
  5. 字段详情/统计/质量（aggregate + profile 复用）。
  6. Pi 薄 facade（读属性页/选择摘要/字段统计，bounded）。
