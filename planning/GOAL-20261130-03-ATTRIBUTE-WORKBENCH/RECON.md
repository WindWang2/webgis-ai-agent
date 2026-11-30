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

## 3. 权威编辑/字段链（子代理 C 回报待整合）

（占位：G14 后端、G32 后端、G19 后端、G44 field_contracts、data profile/quality、权限体系、MapSpec 字段引用 stale 机制、durable jobs/ref 概要。）

## 3. 排重结论（初步）

- **不重造**：feature pages 服务、typed where AST、selection handles、aggregate —— 全部复用。
- **本线真实增量**：
  1. 停靠属性表面板接入权威分页/字段 schema（复用 paged-features/descriptor，与 map-components 共享数据面 hook，不复制第二套）。
  2. AttributeTableSource 薄契约：descriptor+field_schema+field contracts 统一的字段语义（unit/alias/role/editable）+ 行数精确/估计披露 + 源版本绑定。
  3. 类型化排序/筛选 UI（操作符按列类型；nulls ordering 披露；tie-breaker=stable id 核实）。
  4. 表内编辑编排（G14/G32/G19 复用）+ 确认/冲突/回滚 UI。
  5. 字段详情/统计/质量（aggregate + profile 复用）。
  6. Pi 薄 facade（读属性页/选择摘要/字段统计，bounded）。
