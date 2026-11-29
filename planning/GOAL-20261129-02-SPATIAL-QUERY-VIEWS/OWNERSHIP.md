# OWNERSHIP — GOAL-20261129-02（02 线独占文件与共享接线清单）

原则：02 线独占持久空间查询视图领域模块；共享文件只做最小加性接线。
（最终以实际 diff 为准，本文件随实现更新。）

## 预期独占新建

- `app/services/spatial_query_views/`（本线领域包：definition/AST、compile、execute、store、materialize、templates）
- `app/schemas/spatial_query_views_schema.py`
- `app/api/routes/spatial_query_views.py`（如需 REST 面；工具面优先）
- `app/tools/spatial_query_view_tools.py`
- `tests/spatial_query_views/`（单元/契约/旅程）
- `docs/adr/0309-*.md`（本线新 ADR；0306 撞号修复→0308，0307 已被 pi-v170 占用；见 DECISIONS D9）
- `frontend/lib/spatial-query-views/`、`frontend/components/map/spatial-query-*`（条件构建器面板等）
- `planning/GOAL-20261129-02-SPATIAL-QUERY-VIEWS/`（台账）

## 预期共享最小接线（加性，保持排序/邻线可合并）

- `app/tools/__init__.py`：注册 spatial_query_view_tools（追加式）
- `app/main.py` / `app/api/routes/__init__.py`：route 挂载（追加式，如需）
- manifest/catalog 生成物与 i18n 根：经既有生成器/既有键追加
- `frontend/` 导航/面板挂点：追加式
- **ADR 撞号最小修复**：`docs/adr/0306-project-package-exchange.md` → 重编号 `0308`（0307 被 pi-v170 占用，实测后定）+ 更新仓内引用；原因：该撞号使 repo 级 `test_adr_numbers_are_unique` 红且阻塞门禁。本修复在提交时单独 commit 并注明根因。

## 禁止触碰（他线 ownership）

- raster cube / network / Pi host / vendor/pi / cartography acceptance 内核
- Data Fabric federation 内核、linked_exploration 内核、project refresh、workflow modeler、MapSpec 核心
  （只消费其公开接口）
- 其他 worktree 与用户分支
