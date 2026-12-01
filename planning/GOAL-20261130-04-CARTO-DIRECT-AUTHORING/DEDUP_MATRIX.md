# DEDUP_MATRIX — 需求 × 现有能力 × PR × 残余缺口 × 裁决

基线: origin/master 316d8d159（#2300–#2310 已并入）。同批 01/02 线分支已建（无 commit）；03/05 未现。

| # | 需求（任务书） | 现有能力（file:line 证据） | 已做 PR | 残余缺口 | 裁决 |
|---|---|---|---|---|---|
| 1 | 纸面组件选择/拖动/resize/对齐/吸附 | `print-layout-panel.tsx` L422-446 只有 button click 选择；operations.py 有 set_frame/align/distribute 原子 op | 无 | **UI 手势层完全缺失**（drag/resize handles/框选/snap/nudge/tooltip） | 本线核心，新增 overlay 交互层 |
| 2 | 统一 screen px ↔ paper mm 变换 | `units.ts previewScale`（zoom 0.25–4）；paper div 用 mm*scale 定位 | 无 | 无手势故无换算链；DPR/scroll/fit 未处理 | 新增 `paperGeometry.ts`（rect 基换算 + snap + 最小尺寸），纯函数可测 |
| 3 | 手势事务（draft 本地→propose→CAS apply） | reducer draft/committed + generation guard；propose/apply 服务齐备 | 无 | 手势期间逐帧只写本地草稿的机制（pointer 事务、pointercancel、stale 保护） | 前端新增 gesture reducer 扩展；提交仍走 propose→apply 单 CAS |
| 4 | 锁/必需组件手势不可绕过 | 后端 `_assert_locks_preserved`（operations.py L333，含页 override 旁路）+ 前端 locked 投影只读 | 无 | 手势层 UX：locked 显示原因、跳过/拒绝提示 | 前端 UI 门 + 后端权威（已有），不改锁语义 |
| 5 | 属性 inspector 双向绑定 | 数值框已有（L471-487）；typography/legend 部分编辑 | 无 | 组件能力驱动编辑项（text/font/legend/scale/frame binding）按 SUPPORT_MATRIX 裁剪；文本溢出/图例 typed diagnostics 展示 | 扩展 inspector（复用现有控件），不新增编辑引擎 |
| 6 | 草稿预览 ghost vs committed | `preview` 只渲染 committed MapSpec（service.py L364-434） | 无 | 草稿可视化：overlay 直接按 draft frames 显示 + 明确「预览=已提交版」标注；后端有界 draft preview 输入（安全 propose 输入复用） | WP3：preview 路由增加可选 draft plan 入参（服务端只读编译，不落库），或前端 ghost + committed SVG 区分；取**最小**方案：前端 ghost + 显式状态，preview 路由不变；若证据不足再补 draft preview（避免新攻击面） |
| 7 | Agent 感知作者状态（page/frame/selection/锁/revision） | Pi 经 print_layout 工具走同一 service（待 backend agent 确认工具 schema）；无 selection 投影 | 无 | 作者 context 只读投影（inspect 扩展或新 situation 字段），有界 typed | WP3：给 inspect 增加 author_context 段（锁定/选中由 UI 调 apply 时声明）；Agent 工具面已有 propose/apply 语义复用 |
| 8 | Agent 修改 before/after + stale | apply 回执有 changes/adopted_values/SUPERSEDED | 无 | typed proposal 回执已基本齐；补充 UI 冲突刷新保留草稿路径 | WP3 小改 |
| 9 | 多页/页 override/模板复用 | pages.py sync_pages/page_plan/apply_page_overrides；templates save/apply/scope | 无 | 页面切换 UI 已有；跨页 scope 批量操作沿用现有 op 语义 | WP4：现有能力接线 + 诚实回执；不造 scheduler |
| 10 | 真实导出 bytes 验证 | submit_export 全链真实（rsvg/weasyprint），receipt 有 component_boxes_mm + data-g34-map-*-mm | 无 | 测试面：J1 用独立 oracle（PDF 页尺寸 + SVG data-g34 属性 vs plan frames）验证 | WP5：新增 oracle 测试 |
| 11 | 浏览器旅程 | 无 print-layout journey | 无 | J4 Playwright（keyboard/触屏/zh-en/明暗） | WP5 新增 |
| 12 | 性能 | 未测 | 无 | 1/16/32 组件 drag 60fps、preview p95 | WP6 |
| 13 | Pi host / 文件交付 / 属性表 / 批次父层 | 01/02/03/05 线主责 | — | — | 不触碰 |

## 边界声明（五线共享文件接线）

- 本线预计触碰：`frontend/components/workbench/print-layout-panel.tsx`（独占）、`frontend/lib/print-layout/*`（独占）、`frontend/messages/*/workbench.json`（append-only 键）、`app/services/print_layout_authoring/*`（独占）、`app/lib/cartography/print_layout_schema.py`（只 additive 若必须）、`app/api/routes/print_layout.py`（append-only 最小）、tests。
- 不触碰：Pi host、file delivery、attribute table、batch parent、`app/main.py`（预计无需——路由已注册）。
- 共享文件若必须动（如 tool manifest），先 `git diff --name-only origin/master` 对账 01/02 线分支。
