# DECISIONS — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

按序记录；每条含理由与被否决的替代案。

## D1：停靠属性表面板的数据通道 = 前端统一 adapter，复用既有 hook，不新建后端读取端点

- ref 层（`_refId` 存在）：descriptor（字段 schema/计数/revision）+ `fetchFeaturePage`（复用 `lib/data-plane/paged-features.ts`）+ `usePagedLayerTable` 同源身份参数（session/ref/revision/order/where/bbox）。为避免与 map-components hook 行为漂移，停靠面板直接复用 `usePagedLayerTable`，扩展列 schema 来源（descriptor）而非复制 hook。
- inline 层：保留内存路径（现面板逻辑保留为子路径），schema 推导升级为全行有界推导（对齐后端 `collect_field_schema` 语义：type/null_count/min/max，上限 100 键）。
- MVT 无 ref：诚实披露（现状 mvtNote 保留）。
- 被否决：新建 `/attribute-table/*` 后端编排端点 —— descriptor+features+aggregate+binding 四个既有端点已覆盖全部读取需求，再加编排层是重复面。

## D2：字段 schema 合并策略 = descriptor 权威类型 + G44 合同增强（label/unit/enum/nullable/editable 提示）

- 三权威（descriptor field_schema / profiler / G44 合同）口径不同。属性表场景：
  - **类型显示**：descriptor `field_schema.type`（store 时全量单趟，非采样）为主；`field_schema_complete=false` 时显示截断披露。
  - **语义增强**：G44 active 合同 binding（`GET /sessions/{sid}/field-contracts/datasets/{ref}/binding`）提供 label/unit/enum/nullable/form_control —— 有则增强显示（列头 label、单位后缀、类别域），无则不虚构。
  - **可编辑性**：运行时判定（layer read_only 标记 / qualification），合同不做权限源。
- 被否决：为合并新建后端聚合端点 —— 前端两个 GET 足够；且合同是可选增强，不应阻塞表加载。

## D3：类型化排序/筛选 = 复用后端既有语义 + 前端按字段类型出操作符 UI

- 排序：复用 `order` 下推（缺失恒最后、码点序、revision 内稳定、cursor v2 绑 order digest）。UI 列头披露排序语义（nulls last）。不改 `feature_pages.sorted_permutation`。
- 筛选：列菜单按 `field_schema.type` 出操作符 —— number→`between/gte/lte/eq`、boolean→`eq`、string→`eq/contains/startswith/in`；组合进既有 `FilterAst`（`buildSearchFilter` 同族构造器新增 `buildColumnFilter`）。日期字段（合同 type=date/datetime 或 temporal_hint）→ ISO 字符串 between（后端字典序约定，UI 明示 ISO 格式要求）。
- 被否决：后端加 schema-typed 排序（collation/日期类型感知）—— 超出本线所有权（不改 feature_pages 语义），码点序在中文场景确定性成立，UI 披露即可。

## D4：跨页选择 = 复用 G24 selection handle + selection-store，不扩展 store 形状

- 选择超 50 ids：表内「框选/过滤结果选择」走服务端 selection handle（POST /layers/data/{ref}/selection），selection-store 已有 handle/handle_count 透传；停靠面板复用 map-components 的 `useSelectionHandleTable`（选中集视图分页）。
- 表格行多选（本页）：checkbox/shift 区间选择 → publishSelection（≤50 ids 或 handle）。
- 被否决：给 SelectionContext 加 source_version 字段 —— G24 handle 已绑定 (session, ref, content_revision)，服务端承载版本；加字段会破坏既有 selection 测试基线且无增量价值。

## D5：表内编辑 = G14 attribute ops 编排（preview→用户确认→decide），只读源走 G32 提案或派生副本

- 单值/批量改值 → `set_fields` op（G14 preview → 影响面/前后样例确认 → decision approve；`Idempotency-Key` 幂等；CAS revision/fingerprint 冲突→重预览）。
- policy 判定走现有 `allow_safe_attribute`（属性编辑在 policy 允许下免确认，或 confirm_all 全确认——以服务端 policy 为准，UI 不自造权限）。
- 只读源（payload.read_only）：UI 显式提供「创建可编辑副本」（`create_editable_copy`）或「起草提案」（G32 create，草案不含 rename）。
- 字段计算 → 复用 G19（表内「计算字段」入口跳转/调用既有 field-compute API client，preview fingerprint 绑定，不重写引擎）。新增字段后表刷新走 descriptor revision bump。
- 被否决：表内直接 PUT 单元格（无此权威面）；新建 undo 栈（G14 journal 已有 undo/redo）。

## D6：保存筛选 → #2303 query views；导出所选 → 既有 data-delivery ids scope

- 「保存为查询视图」：当前列筛选（FilterAst）+ 可选 bbox → `saveQueryView`（源锚钉 revision）。应用/物化走 query-views-panel 既有流程（CAS），本线只做入口。
- 「导出」：selected ids / filter predicate → `DeliveryScope type:'ids'|'filter'` → 既有 delivery-dialog。不改 downloader（02 线主权）。
- 被否决：属性表内嵌物化/上图按钮直接写 MapSpec —— apply 是 user CAS 动作，入口交给 query-views-panel，避免双写面。

## D7：非空间表（ref:table-）浏览 = WP1 延后决策项（P2）

- 现状：`/features` 契约不含 table payload（columns 形状），无分页 route；无任何 UI 消费 table ref。
- 若做：新增薄 route `GET /layers/data/{ref}/table-rows`（columns payload 的分页/排序投影，复用 feature_pages 预算纪律）——真实增量但优先级低于核心停靠面板。核心验收完成后再评估；不做则保持诚实披露（table ref 不进属性表图层清单）。

## D8：Pi facade 增量 = 最小「属性表读摘要」工具（若 layer_browse_tools 不覆盖字段 schema/统计）

- 既有 `webgis_layer_features_page`（分页读）+ selection_tools + G44 tools 已覆盖大部分；增量候选：把 descriptor field_schema 摘要（bounded）暴露给 Pi 的一个只读工具（如 `webgis_attribute_table_inspect`：字段 schema+行数+revision+选择摘要引用）。
- 只传 bounded typed 数据；不暴露路径/凭据/全表。
- 待 WP2/WP3 落地后按真实 Agent 旅程缺口定夺（避免臆造需求）。

## D9：ADR

- 本线交付含停靠属性表权威化改造 + 编辑编排 UI，值得一篇 ADR：编号动态分配（当前已合并最高 0312；#2311 open 占 0313 → 本线拟用 0314，PR 前重核）。

## D10：命名与放置

- 前端模块目录 `frontend/lib/attribute-table/`（现有规范：lib 下按域分目录如 lib/selection、lib/edit、lib/map-components）。
- 组件保留在 `frontend/components/table/`（现有 attribute-table-panel 所在地）。
- i18n 沿用 `table.json` 命名空间（append 键，双语同步）。
- 若新增后端 route：`app/api/routes/attribute_table.py` 独立文件；`app/main.py` 注册 append-only。
