# 04｜专业制图直接交互、纸面编辑与人机协同 Harness

## 用户旅程与真实结果

G34 既有纸面作者模型（`MapSpec.layout.print_layout`）现在是可交互工作台：

- 纸面 overlay 支持点击/Shift 多选、框选、拖动、8 方向 resize、吸附参考线/网格、尺寸 tooltip、键盘 nudge（0.5mm / Shift 5mm）、Esc/pointercancel 取消。
- 手势期间只更新本地 ghost；显式 Apply 才将 committed↔draft diff 成最小 operation 集，经同一 `propose → apply → SetLayoutIntent → CAS` 链提交。无法最小表达的变化（模板/页册/组件增删）退回 `replace_plan`，锁与校验仍由后端收口。
- 页级编辑写 `atlas.pages[*].overrides`，不误改基础版式或其他页；草稿级 undo/redo 有界，提交后撤销沿用系统 agent_undo/checkpoint。
- UI 显式发布有界编辑现场（当前页/选中组件/草稿存在性），Agent 经 inspect 工具与 GIS Situation 的 `print_authoring` 事实读取；未发布 = absent，不猜“无人编辑”，用户草稿内容不上传。
- 草稿预览复用真实编译器（只读、零持久化、`plan_source=draft`），与 committed 预览明确区分；导出仍走既有 PDF/SVG/PNG 与 artifact 交付链。

真实旅程已覆盖：成都小学分布 MapSpec → 用户手势式编辑 → Agent 经真实注册工具修改 → 用户锁拒绝 → `UndoAgentCommitIntent` → 真实 PDF/PNG/SVG 字节独立 oracle；以及 stale、锁批处理零写入、取消、迟到预览。浏览器 J4 验证拖动→最小 op CAS、Esc、键盘、草稿预览、导出、暗色主题。

## 范围 / 非目标

**范围**：print-layout 作者 UI、屏幕↔毫米手势模型、typed operation 接线、草稿与真实预览、作者上下文、页级作用域、测试/性能/文档。

**非目标**：不重做模板库、出版 IR、成图验收/诊断修复、atlas scheduler、MapLibre renderer；不改 Pi host/vendor pin（01）、文件目录/下载（02）、属性表（03）、批次父层（05）。不新增迁移、第二 store/undo/锁/事件系统。

## 基线与最终 SHA / Pi pin

- base：`316d8d1590c016150d586059d2f2f9ca004d6266`（fetch 复核；任务 pin 一致）
- 最终候选：`8f06ce399`（最终功能代码；R1/R2 修复与独立闭环复核通过，规划证据在其后提交）
- vendor/pi：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0 pin 一致）
- branch/worktree：`zcode/goal-carto-direct-authoring-20261130-20261130T154958Z` / `webgis-carto-direct-authoring-20261130T154958Z`

## 去重与 ownership

- 复用 G34 service/operations/units/validator、G15 frame/atlas/page override、既有 export renderer/acceptance、ToolRegistry/Dispatcher、MapSpec CAS/provenance/undo。
- 独占：print-layout panel/overlay/lib、author_context、相关测试与文档。
- 共享仅 additive：`app/page.tsx`、`map-studio-tab.tsx`、workbench i18n、e2e registry、gis_situation、print_layout routes/tools。
- 并发对账：01/02/03/05 分支已出现；02 的 PR #2311 与 03 分支均追加 e2e registry。03 已占用 `j53`，本线已改号为 **`j54`**，其余共享文件无重叠。

## 设计决策 / 共享权威

- 毫米是唯一持久坐标；pointerdown 快照 + 单次换算 + μm 舍入，杜绝累计漂移。
- 手势 = 现有 op 组合，不新增 op；显式 Apply = 一次 CAS；草稿级撤销与系统撤销分层。
- 工作台宿主上移到 shell 层：既有 aside 的 `transform: translateX(0)` 把 fixed 模态困在 z-40 层叠上下文，地图 chrome 会覆盖模态右侧（浏览器 hit-test 实证）。React portal 因本应用委托边界被否决（实测 portal 内事件不派发）。
- 指针链路使用原生监听（document move/up/cancel + root lostpointercapture），交互元素不启动手势，避免 pointer capture 吞掉按钮 click。
- 作者上下文有界、易失、只读投影；草稿预览只读编译；`cartography_remediation.py` 不存在，诊断修复 authority 仍是 #2302 的 visual_repairs 集群（未触碰）。

## 兼容性 / 迁移 / 回滚

- 无 schema / migration 变更；`print_layout.v1` 与旧地图字节路径不变。
- preview 默认路径不变；新增可选 `plan_override` 才启用草稿编译。
- 所有新 API 都有 owner/session 守卫；回滚 =  revert 本分支（无数据迁移、无远端配置变更）。

## 测试矩阵（真实命令 / 数量 / 退出码）

| 命令 | 结果 |
|---|---|
| `pytest tests/cartography/test_g34_direct_authoring.py tests/cartography/test_g34_paper_production.py tests/integration/test_g34_direct_authoring_journey.py tests/cartography/test_g34_apply_chain.py tests/unit/tools/test_print_layout_tools_p2_fixes.py` | **106 passed**（含真实 HTTP 契约与 G34 oracle 全量） |
| `pytest tests/cartography/test_g34_print_layout_authoring.py tests/integration/test_pi_g34_print_layout_journey.py` | **39 passed, 1 env-skip** |
| `pnpm vitest run lib/print-layout components/workbench/print-layout-{panel,overlay}.test.tsx test/i18n` | **170 passed (17 files)** |
| `pnpm exec playwright test e2e/journeys/j54-print-layout-direct.journey.ts` | **2 passed**（j54；Escape 关闭 modal 后重开亦验证） |
| `pnpm exec playwright test e2e/journeys/j16-frame-product.journey.ts` | 1 passed（邻近回归） |
| `pnpm exec tsc --noEmit` | 干净（除 j28 既有基线错误，03 线文件） |
| `pnpm exec eslint <全部触碰前端文件>` | 0 error / 0 warning |
| `ruff check <本线 Python 文件>` | All checks passed |
| `scripts/ci-local.sh --fast` | **基线红**：ruff lane 在 master 同环境同命令已有 26 个 `::error`，全在他人既有文件；本线 2 个 F401 已修。后续 lane 手动跑过（见 TESTS.md） |

性能门禁：pointermove 纯计算 p95 <16ms @32 组件、guides O(n) <2ms、32 组件 diffPlans p95 <16ms；吞吐校准低于地板时显式 SKIP（同仓库既有 perf 纪律）。详细证据见 `planning/GOAL-20261130-04-CARTO-DIRECT-AUTHORING/TESTS.md`。

## 已知边界 / 未验证项

- Pi 子进程旅程沿用 `PI_JOURNEY_E2E=1` opt-in；本轮未构建 vendor Pi，因此该车道按既有门显式 skip。真实 ToolRegistry 工具调用已在 J1 覆盖。
- 全量 real-services-smoke / db-migrations 容器 lane 未跑；本线无迁移，真实 SQLite store + 导出渲染 + 浏览器已跑。
- `frontend/e2e/journeys/j28-query-views.journey.ts` 的 3 个 TS 错误为 master 既有（另一 worktree 同命令复现），未越界修复。

## 审查

状态：**ready**（核心验收与本地门禁通过；线上 CI 未等待）。

R1：三名独立 reviewer 发现 29 项 correctness/security/UI/性能问题，已全部修复并复验（详见 `REVIEW_R1.md`）。R2 交叉复审发现的 session 绑定/HTTP 契约/页语义/rebase 同页合并问题已修复并复验（98 backend / 170 frontend / j54 2）。最终独立闭环复核 PASS，无剩余 P0/P1/P2。

已知资源边界：HTTP 取消保证取消后不持久化；PDF WeasyPrint 线程与已启动 rsvg 子进程不能被强制终止，取消延迟到当前渲染步骤结束。

生产 build 编译成功，但在 TypeScript lane 被既有 j28 类型错误阻断（master 基线，03 线文件）；本线 tsc 干净。

CI: not_waited
