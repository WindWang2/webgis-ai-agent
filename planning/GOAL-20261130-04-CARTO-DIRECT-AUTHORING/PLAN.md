# PLAN — GOAL-20261130-04-CARTO-DIRECT-AUTHORING

任务书 WP 边界内，落地顺序按「先纯函数后 UI 后链路」；每个 WP 有 red→green 测试与独立 commit。

## 架构决策（D 系列，详见 DECISIONS.md）

- D1 手势只产生 **现有 operation 语义**（set_frame/align/distribute/reorder/set_visibility…），不新增 op；提交仍走 propose→apply 单 CAS（`replace_plan` 保留兼容，交互路径改用**最小 op 集**避免无关字段被整份覆盖）。
- D2 屏幕坐标换算纯函数化：`paper-geometry.ts` 输入 `{rect, scale}`，输出 mm；精度 0.001mm（μm 级四舍五入）防浮点漂移；缩放只改 scale 不改持久 mm。
- D3 手势事务：pointerdown 拍快照（frames+revision+draft epoch）→ move 只写本地 ghost（rAF 合帧）→ up 产出有界 op（≤32）→ propose 校验 → 用户可见确认（现 UI 的 Apply 即确认；拖动结束直接 apply 走 CAS，失败回滚快照）→ pointercancel/Esc/blur 恢复快照。
- D4 草稿可视化 = 本地 overlay ghost + 明确「预览=committed」标注；后端 preview 增加**可选** draft plan 入参（只读编译、零持久化、字节预算同 preview），UI 在预览按钮上区分草稿/已提交两种语义。
- D5 Agent 作者感知 = `author_context.py` 有界内存注册表（UI 经新小路由显式发布 page+selection，服务端对 plan 校验）+ inspect 回执 additive 段 + situation `_cartographic` 章节 additive 段。不暴露用户 draft 内容；只暴露 committed 派生事实 + 显式发布的 selection。
- D6 锁 UX：locked 组件拖动直接拒绝（前端即时 toast/描边原因 + 后端权威 PRINT_LAYOUT_LOCKED_COMPONENT 双保险）；skip_locked 仅由显式工具语义使用，UI 手势不用。
- D7 z-order 只经 reorder op（选择集内重排）；不支持自由 z 写入。

## 实施顺序

1. **WP1** `frontend/lib/print-layout/paper-geometry.ts`（纯函数 + vitest property tests）
   reducer 扩展（gesture/nudge/marquee/external-revision stash）+ contracts.test.ts
   后端无 schema 变更确认测试（现有 38 用例回归）
2. **WP2** panel overlay：selection 层/handles/drag/marquee/snap guides/tooltip/键盘 nudge/触摸 capture；
   inspector 能力裁剪编辑（复用现有控件）+ i18n 键 + 暗色/语义 token；
   vitest 交互测试 + a11y 测试
3. **WP3** author_context.py + 路由 + inspect/tool/situation 投影 + preview draft 入参；
   后端 pytest（含 stale/锁/边界/不持久化证据）；UI↔Agent 冲突保留草稿（revision 对账订阅）
4. **WP4** 多页/override/模板复用验证测试（后端 oracle + UI 页切换 scope 断言）；导出 oracle（PDF 物理页尺寸、SVG data-g34 边界 vs plan frames、component_boxes_mm 对拍）
5. **WP5** J1-J3 真实服务旅程（FastAPI+SQLite+真实编译导出+Pi 受控 stub LLM 真实 dispatcher）；
   J4 Playwright journey（stub API 模式 + 键盘/触屏/双语言/明暗 + 坐标断言而非截图）
6. **WP6** 性能测量脚本 + 记录（1/16/32 组件 drag fps、preview p95）+ 回归全绿 + 文档
7. 终验门禁 + R1/R2 + PR

## 测试矩阵（持续更新于 TESTS.md）

- 后端：`pytest tests/cartography/test_g34_print_layout_authoring.py tests/cartography/test_g34_apply_chain.py tests/cartography/test_g34_direct_authoring.py tests/integration/test_pi_g34_print_layout_journey.py tests/unit/tools/test_print_layout_tools_p2_fixes.py`
- 前端：`pnpm vitest run test/lib/print-layout`、typecheck、lint、build
- E2E：`pnpm exec playwright test print-layout`
- 全局：`scripts/ci-local.sh --fast` + 相关完整门禁

## 风险与缓解

- R1 交互层与既有 button 选择/键盘语义冲突 → 保留原 button 为可访问 fallback，overlay 作为增强层（同一 reducer）。
- R2 整份 replace_plan 丢页 override → 交互提交改最小 op；replace_plan 仍可用于显式「应用全部」。
- R3 与 01/02 线共享文件冲突 → PR 前对账 rebase。
- R4 rsvg/weasyprint 等本地依赖缺失 → 按仓库 baseline 如实记录，区分本线回归。
