# DEDUP MATRIX — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

需求（任务书 §2-§8）× 现有能力 × 本线裁决。裁决缩写：**复用**（直接消费）/ **接线**（薄编排/adapter 接入）/ **新增**（真实缺口，加性）/ **不改**（他线主权或既有权威语义）。

| # | 需求 | 现有能力（file:line） | 残余缺口 | 裁决 |
|---|---|---|---|---|
| 1 | 权威分页数据源 | `GET /layers/data/{ref}/features`（layer.py:130）cursor/order/where/bbox/fields/v-guard；`feature_pages.py` 服务 | 停靠 attribute-table-panel 完全未接（inline 前 50 行猜列） | **接线**：停靠面板走 `usePagedLayerTable` 同源数据面（inline 层保留内存路径，统一 adapter） |
| 2 | 字段 schema | descriptor `field_schema`（type/null_count/min/max/samples≤100 键，ref_descriptor.py:175）+ `field_schema_complete` | unit/alias/semantic role/editable/domain 缺；UI 未消费 schema | **新增**（薄）：attribute_table 源契约合并 descriptor schema + G44 field contracts（待 C 报告确认）；前端列 schema 类型化渲染 |
| 3 | 类型化排序 | `order` 单字段下推：稳定排序、缺失恒最后、桶序（数值<字符串）、FC 自然序 tie-break（feature_pages.py:263-279） | 无（后端语义已定）；UI 未暴露类型化提示 | **复用**：如实披露语义（nulls last、码点序、revision 内稳定）；不改 feature_pages |
| 4 | 类型化筛选 | `where` typed AST：eq/ne/in/between/gte/gt/lte/lt/contains/startswith + and/or/not（feature_pages.py:297+） | UI 只有 or-contains 搜索框；列类型感知操作符缺失 | **接线**：列菜单按 field_schema 类型出操作符（数值 between、类别 in、文本 contains、布尔 eq）→ 复用 FilterAst 构造 |
| 5 | cursor 版本绑定 | cursor 绑 order digest；`v` revision guard → 409 current_revision（layer.py:195-199,239-243） | 停靠面板无 409 处理 | **复用**：paged-table-data 已处理（conflict→reload）；停靠接入后继承 |
| 6 | 行数精确/估计/未知 | `feature_count`（descriptor 精确）、`total_matching`（可证才给）、`truncated`/`scanned` 披露 | UI 呈现不全（停靠只有 rows.length） | **接线**：停靠呈现 actual/estimated/unknown 三态 |
| 7 | 跨页选择保留 | G24/P3 selection handles（selection_handles.py）+ selection-store handle/handle_count；map table-panel 已接 `useSelectionHandleTable` | 停靠面板无 handle 视图、无跨页选择语义 | **接线**：停靠复用 selection-handle-table hook；选择超 50 ids 走服务端 handle |
| 8 | 地图↔表单真相 | selection-store 单真相 + id_field + `getSelectionIdFilterExpression`；MVT 权威拾取 mvt-pick.ts | 停靠面板高亮已有；MVT/ref 层选择→表定位无 | **接线**：停靠消费 selection（含 handle 样本集）+ 权威 fid resolver |
| 9 | 表内单值/批量编辑 | G14 feature edit（preview/decide/undo/redo/impact）+ G32 proposals；**表内编辑入口不存在** | 表内编辑编排 UI | **新增**（编排，复用权威）：单值/批量→G14 ops 或 G32 提案；无写权限→显式派生/提案路径 |
| 10 | 字段计算入口 | G19 field_compute（catalog/describe/plan/preview/execute/cancel；expected_fingerprint；no-collision）；侧栏面板已存在 | 属性表内入口（选中行/字段上下文直达） | **接线**：表内「字段计算」入口→G19 既有面板能力/客户端（不重写引擎） |
| 11 | 保存筛选/应用上图 | #2303 query views（保存/物化/apply user CAS/stale diff） | 属性表筛选→保存视图无直达 | **接线**：「保存为查询视图」按钮→query-views API（条件=当前筛选 digest） |
| 12 | 字段统计/质量呈现 | aggregate 端点（layer.py:288）+ data profile/quality 服务（待 C 确认）；G44 contracts | 字段详情抽屉 UI | **新增**（UI 编排）：字段详情=descriptor schema+aggregate+quality 引用 |
| 13 | 制图消费（选中行→分析/样式） | linked exploration、thematic authoring、diagram symbols 等 Pi/UI 入口 | 属性表发起入口 | **接线**（最小）：选中集→既有交付/探索/查询视图入口；不新建样式引擎 |
| 14 | 数据交付 | data-delivery `DeliveryScope type:'ids'|'filter'`（data-delivery.ts:36-45）+ delivery-dialog | 属性表「导出所选/导出过滤结果」入口 | **接线**：范围映射 ids/filter → 既有 dialog（不改 downloader，02 线主权） |
| 15 | Pi 属性读取 | `layer_browse_tools`（Track B M14：分页/typed 过滤/视口统计只读面，app/tools/__init__.py:181）+ `selection_tools`（G24 pick_detail/selection_inspect） | 需核实覆盖面（字段 schema/统计摘要） | **待 C/B 报告**后定：可能零新增或薄 facade |
| 16 | 编辑历史/undo | G14 undo/redo + 血缘；ADR-0285 IR 上行 | 表内入口提示 | **接线**：编辑 UI 展示既有历史入口 |
| 17 | 100k 行性能 | usePagedLayerTable 200/页 + 服务端分块 + 虚拟化（表已有压力测试） | 停靠面板接远程分页后的 100k journey | **新增**（测试）：J4 真浏览器 |
| 18 | i18n zh/en | table.json/mapTable.json 机制 + key-completeness 测试 | 新增键 | **新增**：双语键同步 |

## 与其他四线边界核对（20261130 批）

| 线 | 主责 | 与本线重叠文件 | 裁决 |
|---|---|---|---|
| 01 | Pi host/权限代际 | app/main.py、app/tools/__init__.py | 本线 append-only 注册一行；不改 host |
| 02 | generated files/交付 | app/main.py、tools/__init__.py、api-docs.md、openapi 快照、chat.json i18n | 本线不动 generated_files 域；共享文件 additive；delivery 只消费既有 API（PR #2311 未改 delivery API） |
| 04 | print-layout | app/main.py、tools/__init__.py、ADR 编号 | ADR 动态分配（0314 起，PR 前重核） |
| 05 | batch param 父层 | tools/__init__.py、ADR 编号 | 同上；截至 WP0 未发现其分支/PR（未验证项，PR 前再对账） |

## 明确不做（非目标）

- 不重写 feature_pages 排序/筛选语义、不建第二套查询/SQL 生成器、不重写 G14/G19/G32 引擎。
- 不改 map-components table-panel（MapSpec 渲染器）既有行为——它已是权威参照；停靠面板与它共享数据面 hook。
- 不重写 selection-store 语义（加性兼容如需携带 source_version，须回归全部既有 selection 测试）。
- 不改下载传输/生成文件（02）、Pi host（01）、纸面版式（04）、workflow 批次（05）。
