# LEDGER — 执行台账（每阶段更新；恢复点）

环境: worktree `/home/kevin/projects/webgis/webgis-carto-direct-authoring-20261130T154958Z`,
branch `zcode/goal-carto-direct-authoring-20261130-20261130T154958Z`, base 316d8d159。
venv: uv-synced clone（.venv 可用）；frontend node_modules: pnpm（lockfile 还原）。

## 提交

| commit | 内容 |
|---|---|
| ad7db2a27 | WP0 planning docs（BASELINE/RECON/DEDUP/OWNERSHIP/PLAN） |
| f7649f25c | WP1 paper-geometry + plan-diff + reducer 手势事务（41 vitest） |
| 49f0c5cba | WP2 overlay + panel 集成 + 最小 op apply + drift rebase + i18n（60 vitest） |
| (WP3 pending) | author_context + inspect/preview/工具/situation 接线 + 13 pytest |

## 关键实现事实（恢复用）

- `frontend/lib/print-layout/paper-geometry.ts`: 起点基准换算（无累计漂移）、μm 舍入、snap 引擎（参考线+网格）、marquee、align/distribute 镜像后端 op。
- `frontend/lib/print-layout/plan-diff.ts`: committed↔draft → 最小 op（同值分组批量；z 全组件 0..n-1 归一化→单个 reorder op；不可表达 → fallbackReplace=true 走 replace_plan；>32 op 同 fallback）。
- `frontend/lib/print-layout/contracts.ts`: reducer 增 gesture-begin/ghost/commit/cancel（ghost 只渲染不写 draft）、undo-draft/redo-draft（有界 50）、external-drift；load-ok/apply-ok/restore-committed 清栈。
- `frontend/components/workbench/print-layout-overlay.tsx`: pointer-capture 手势层。**关键坑（已修）**：cancel 必须经稳定 ref（cancelRef），否则任何父重渲染（含 ghost 渲染）经 effect cleanup 取消活跃手势；resize 把手是**兄弟节点**，组件 id 用 data-print-handle-for 携带（closest 找不到）。
- `frontend/components/workbench/print-layout-panel.tsx`: apply=diffPlans 最小 op（fallback replace_plan）；草稿 500ms 防抖 propose 展示 typed issues（不提交）；外部 revision 漂移 → banner + rebase（先取草稿快照再 load 新 committed，diff 出 op 以新 revision apply）；author-context 400ms 防抖发布；dirty 时 preview 带 plan=草稿（plan_source=draft 徽标）。
- `app/services/print_layout_authoring/author_context.py`: 进程内有界（256 会话 FIFO / 32 选中）编辑现场；publish 校验整笔拒绝零写入；project 对 committed 计划复核（未知 id 披露），absent=None。
- `service.py`: inspect 增 author_context 段（configured 分支）；preview 增 plan_override（validate → 只读编译 → plan_source=draft + plan_fingerprint；零持久化；默认路径字节不变）。
- `routes/print_layout.py`: PreviewBody.plan 可选；POST/DELETE /author-context。
- `tools/print_layout_tools.py`: PreviewArgs.plan；inspect 描述声明作者上下文。
- `gis_situation/{contract,compiler,projection}.py`: MapContext.print_authoring SitFact（additive 默认 unknown）；compile_map(session_id kw-only，旧调用零改动)；projection `_render_print_authoring`（<print_authoring> 围栏，untrusted=True）。

## 测试台账（TESTS.md 有完整命令）

- backend: test_g34_direct_authoring.py 13 passed；apply_chain+tools 10 passed；T01-T38 oracle+Pi journey 回归后台验证中。
- frontend: print-layout 相关 60 passed（panel 3 / contracts 18 / geometry 18 / plan-diff 10 / overlay 12 → 61？实数 60，以最后一次跑为准）；tsc 干净（e2e/j28 为 master 基线失败，03 线文件，不碰）；eslint 0 error。
- 已知基线失败: `frontend/e2e/journeys/j28-query-views.journey.ts` TS2399（master 已存在，在另一线 worktree 同样复现）。

## 待办（续作入口）

- WP3 收尾: 回归确认 → commit。
- WP4: 多页/override/模板复用验证 + 导出 oracle 测试（PDF 物理页尺寸、SVG data-g34 边界 vs plan）。
- WP5: J1-J3 真实服务旅程（FastAPI+SQLite+真实编译导出）；J4 Playwright journey（mock api-stubs 模式，参考 j28 的 defaultWorld/bootstrapMock）。
- WP6: 性能测量（drag fps / preview p95）+ 用户帮助文档 + 回归全绿。
- 终验: ci-local.sh --fast、R1/R2 review、PR。
