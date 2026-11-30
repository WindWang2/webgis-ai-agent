# LEDGER — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

实际用量：模型侧无精确 token 计数接口可用 → **unknown**（不编造）。按 WP 记录 commit/测试证据。

## 基线（BASE = 316d8d159，2026-11-30）

- 后端基线测试（首次运行，`--no-cov`）：`pytest -q tests/unit/test_feature_pages.py tests/unit/test_spatial_query_views_route.py tests/data/test_field_compute_api_v1.py` → **25 passed**（11.4s，exit 0）
- 前端基线测试：`pnpm vitest run components/table lib/selection/selection-store.test.tsx` → **34 passed**（7 files）
- 基线 typecheck 失败（同一环境同一命令 `pnpm typecheck`，pristine 316d8d159 worktree + symlink node_modules 复验）：`frontend/e2e/journeys/j28-query-views.journey.ts` 3 个 TS2339（`mapspec`/`_cartographic_mutation_revision` 属性不存在）——**既有基线失败，非本线回归**；本线新增文件 0 错误。

## WP0（完成）

- 9cd11042e docs(planning): WP0 baseline/ownership/plan
- 37e1ea64a docs(planning): RECON 前端全景 + DEDUP matrix
- 4144cde92 docs(planning): RECON 权威链整合 + DECISIONS D1-D10
- 三个 Explore 子代理完成全库勘察（feature_pages 后端契约 / 前端属性表与选择链路 / 编辑字段合同权限链）

## WP1（完成）

- 6116dbeec feat(attribute-table): typed field schema derivation + column filter AST builders（21 tests red→green）
- d07cab586 feat(attribute-table): unified source adapter（channel 裁决 + descriptor schema + G44 增强 + 下推合成）
- 测试：lib/attribute-table 26→33 tests（含 hook 测试）；lib/map-components 回归 147 passed；typecheck 本线 0 错误。

## WP2（进行中 → phase 1 完成）

- attribute-table-sort.ts + 测试（7 tests，缺失恒最后/稳定/100k）
- attribute-table-cells.ts（null→''、有限数值、有界截断）
- attribute-column-menu.tsx（typed 操作符菜单，buildColumnFilter 校验门）
- attribute-table-panel.tsx 重写（V8）：ref 通道（descriptor schema/服务端分页/typed 下推/错误横幅/披露/翻页/仅看选中）+ inline 通道（typed 排序/本地求值/搜索）+ 选择（单选/ctrl 多选≤50/handle 视图）+ 计数披露行
- attribute-table-panel.v8.test.tsx（8 tests）+ 旧 panel 测试更新（计数行解析；其余 DOM 契约保持）
- paged-table-data.ts 加性 `columnWhere` 参数（既有调用方不受影响，table-panel* 回归 34+ 全绿）
- linkage.ts 加 `composeWhereAnd`（平面 and 合成）；column-filter 委托之
- i18n table.json zh/en append（colMenu.* 等 30 键，双语同步；key-completeness 测试通过）

## 待办（WP2 剩余 → WP3-6）

- WP2 剩余：query-views 保存入口（「保存为查询视图」）、导出所选入口（data-delivery ids scope）→ 归入 WP4/WP5 入口接线
- WP3：表内编辑（G14 set_fields 编排 + 只读源提案/副本路径 + G19 字段计算入口）
- WP4：字段详情抽屉（descriptor schema + aggregate + 合同）+ 制图/交付入口
- WP5：J1-J4 真旅程（Playwright + 真服务）
- WP6：性能梯度 + ci-local 门禁
