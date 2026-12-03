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

## WP2-WP4（完成）

- e942d9602 WP2 phase 1（V8 停靠面板：ref/inline 双通道 + typed 菜单 + 披露 + handle 视图）
- 441632033 WP2 phase 2（选择全部过滤结果=服务端 where-scope handle + 保存查询视图入口）
- d46e68eac WP3（G14 preview→确认→decide 编排 + G32 提案/副本回退 + G19 轻事件跳转）
- cfc8e6e4a WP4（字段详情抽屉 + 交付 presetScope 入口）
- b562b715b WP5 mock（j53 三旅程 + registry）
- b37860d49 real 档 + 共享 P1 ijson Decimal 修复 + j28 基线类型修复 + 栈编排脚本
- （尾随）test: drop unused import（ruff 0.16.8 与基线持平）

## WP5 real 档诚实结论

见 TESTS.md「未验证/阻塞」：R1/R2 旅程已就位（nightly provision 后可跑），本地 Pi 子进程环境阻塞未跑绿；共享 P1（ijson Decimal → 上传注册全线失败）已真实复现/修复/回归（价值独立于旅程）。

## WP6 门禁（全部实测）

- 后端回归 98 passed（feature pages/query views/field compute/layer browse/selection handles/Decimal 回归/features HTTP 契约）exit 0
- ruff（CI pin 0.16.8）25=25 基线持平（零新增）；mypy 1=1 基线持平（他线文件）；主 tsc 0 errors（j28 修复解锁）；test tsc 2=2 基线持平
- eslint 本线文件 0/0；pnpm build EXIT=0（基线红 → 修复后绿）
- e2e mock：j53 3 passed + 全量相关 vitest 子集全绿；registry 一致性 37 passed
- ci-local --fast：ruff 步骤因 25 个基线既有错误退出 1（25=25 持平，非本线回归；其余步骤已分项实测如上）
- 前端全量 vitest：**6587 passed / 50 failed（10 files）** —— 失败文件全部为本线未触碰的 map-panel 族/geoai/import-workbench/carto-ir golden/topology-workbench；**基线平价证据**：同一 10 文件子集在 pristine 316d8d159（symlink 本线 node_modules）同样 **50 failed / 10 files**（maplibre/WebGL 环境依赖失败）——非本线回归，零回归结论成立


## R1/R2 独立 Review（完成）

- R1 三评审（A/B/C）共报 P1/P2/P3；逐条 confirmed/disproved-with-evidence 见 REVIEW_R1.md。
- R1 修复提交 b55c33316、b9ae26d2c（身份/时窗/Esc/Portal/选择错误态/ARIA/预算/非有限双闸等）。
- R2 三评审复核 R1 修复，发现 6 项残余（100k 布局等待、未知 handle、选择视图 id_field、第17条筛选降级、交付 Esc、菜单焦点）；全部 fixed + 回归，见 REVIEW_R2.md。
- R2 后最终回归：前端 **454 passed**（串行）；j53 mock **3 passed**；后端 **121 passed**；主 tsc 0；eslint 0/0；production build EXIT=0。
- PR 状态：**draft**（real 档核心旅程本机 Pi 环境阻塞未验证；仓库 map/selection 既有基线红 50=50，非本线回归）。

## PR 交付

- PR：#2314 — https://github.com/WindWang2/webgis-ai-agent/pull/2314
- 状态：**draft**（real 档核心旅程本机 Pi 环境未验证；不以 mock 冒充 real）
- 分支：`zcode/goal-gis-attribute-workbench-20261130-20261130T181419Z`
- 最终代码提交：`a34ea489e`；最终文档提交：`c16df9046`
- CI: not_waited
