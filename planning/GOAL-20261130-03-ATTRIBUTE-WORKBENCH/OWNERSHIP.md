# OWNERSHIP — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

## 本线独占（可写）

- 前端属性表：`frontend/components/table/**`（attribute-table-panel 及新拆分组件/hook/adapter）
- 前端属性表状态：`frontend/lib/attribute-table/**`（新目录：source adapter、分页 hook、类型化排序/筛选、编辑编排）
- 属性表相关 i18n：`frontend/messages/{zh-CN,en-US}/table.json`（现有命名空间）及新增键
- 属性表 REST facade（若需新增薄端点）：`app/api/routes/attribute_table.py`（新文件）、`app/schemas/attribute_table_schema.py`（新文件）
- 属性表服务层：`app/services/attribute_table/**`（新目录，编排 feature_pages/query views/field_compute 既有权威）
- 属性表 Pi 薄 facade 工具（若需）：`app/tools/attribute_table_tools.py`（新文件）
- 相关测试：`tests/test_attribute_table_*.py`、`frontend/.../attribute-table*.test.tsx`、`frontend/e2e/journeys/j*.journey.ts`（新 journey 编号顺延）

## 只读消费（不修改语义）

- `app/services/spatial_query_views/**`（#2303）— 保存视图/条件/物化/分页真相
- `app/api/routes/field_compute.py`、`app/services/data_preparation/field_compute/**`（G19）
- G14 durable feature edit、G32 feature_proposals（服务与 route 只读调用）
- G44 field contracts、data profile/quality（`app/services/gis_harness/data_qualification.py`）
- feature_pages 权威分页服务与其 route
- selection-store（`frontend/lib/selection/selection-store.ts`）— 消费其契约；如需加性扩展（如 source_version 字段）以最小兼容方式并回归测试
- data-delivery receipt 接口（02 线主权；我只调用既有入口，不改 downloader）

## 共享文件（append-only / 最小接线）

- `app/main.py`（route 注册一行级）
- `app/tools/__init__.py`（tool 注册）
- `docs/api-docs.md`、OpenAPI 快照（用生成器再生成，不手改漂移）
- `docs/integration/ownership.json`（按仓库流程追加条目）
- `docs/adr/`（新 ADR 编号动态检测，0314 起，PR 前重核）
- frontend shell 接线（面板注册点，若需要）
- `frontend/e2e/helpers/registry.ts`（journey 注册 append）

## 其他线主权（本线不改）

- 01：Pi host、vendor pin、权限代际
- 02：generated files、下载传输、成果 UI（PR #2311）
- 04：print-layout 纸面操作、authoring context
- 05：有界参数批次父层、child workflow
