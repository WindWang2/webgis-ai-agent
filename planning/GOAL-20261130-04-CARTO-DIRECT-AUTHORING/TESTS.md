# TESTS — 真实命令、退出码、计数、边界

环境：worktree `webgis-carto-direct-authoring-20261130T154958Z`；venv=uv sync clone；node_modules=pnpm。
所有命令在 worktree 根或 frontend/ 下执行。

## 基线（本任务开始时）

| 命令 | 结果 | 说明 |
|---|---|---|
| `pytest tests/cartography/test_g34_print_layout_authoring.py` | **39 passed, 1 skipped**（94.9s） | skip=T33 缺字度量（环境字型相关，既有 skip 纪律） |
| `pytest tests/cartography/test_g34_apply_chain.py tests/unit/tools/test_print_layout_tools_p2_fixes.py` | **10 passed**（78.7s，WP3 后回归） | |
| `pytest tests/cartography/test_g34_print_layout_authoring.py tests/integration/test_pi_g34_print_layout_journey.py` | **39 passed, 1 skipped**（92.8s，WP3 后回归） | Pi journey 在无 PI_JOURNEY_E2E 下按门显式 skip |

已知基线失败（非本线引入）：`frontend/e2e/journeys/j28-query-views.journey.ts`
TS2399×3 —— master 上已存在（在 raster-cube worktree 上同样复现，03 线文件，
本线不碰、不声明修复）。

## 本线新增（红→绿证据）

- **红→绿#1（手势取消 bug）**：overlay 首次交互测试 `drag commits` 红——
  真实组件 bug（effect cleanup 依赖 `cancelGesture`，父重渲染即取消活跃手势，
  生产中第一次 ghost 渲染就会杀掉手势）；修复为 `cancelRef` 稳定句柄 → 12/12 绿。
- **红→绿#2（resize 把手兄弟命中）**：`resize handles … commit` 红——把手是
  选中框的兄弟节点，`handleEl && box` 永假；修复为 `data-print-handle-for` → 绿。
- **红→绿#3（z-reorder 连续性）**：plan-diff z 测试红——changed 集合不含 z
  未变组件导致 0..k-1 判定失败；修复为全组件按 draft z 归一化（与后端 reorder
  精确互逆）→ 绿。
- journey 侧发现的产品纪律（非 bug）：拖动出安全区 → 前端预检阻断 Apply
  （outside_safe_area typed error）——journey 目标改为安全区内并保留断言。

## 本线测试矩阵（最终口径）

| 层 | 命令 | 结果 |
|---|---|---|
| 前端单测 | `pnpm exec vitest run lib/print-layout components/workbench/print-layout-overlay.test.tsx components/workbench/print-layout-panel.test.tsx` | **62 passed**（contracts 18 / paper-geometry 18 / plan-diff 12 / overlay 12 / panel 3 → 以最终跑为准 62） |
| 前端性能门禁 | `pnpm exec vitest run lib/print-layout/paper-geometry.perf.test.ts` | **3 passed**（pointermove p95<16ms@32 组件、guides O(n)<2ms、diffPlans p95<16ms；吞吐地板校准，争抢显式 SKIP） |
| 前端类型 | `pnpm exec tsc --noEmit` | 干净（除上述 j28 基线失败） |
| 前端 lint | `pnpm exec eslint lib/print-layout components/workbench/print-layout-{panel,overlay}.tsx` | 0 error 0 warning |
| 后端 WP3 | `pytest tests/cartography/test_g34_direct_authoring.py` | **13 passed**（76.5s） |
| 后端 WP4 | `pytest tests/cartography/test_g34_paper_production.py` | **6 passed**（90.0s；含 pypdf 物理页尺寸、SVG data-g34 XML oracle） |
| 真实服务旅程 | `pytest tests/integration/test_g34_direct_authoring_journey.py` | **2 passed**（93.7s；J1 用户→Agent→undo→导出全链 + J3 stale/锁/取消/迟到预览；重阶段 flock 内媒体编码） |
| 浏览器旅程 J4 | `pnpm exec playwright test e2e/journeys/j53-print-layout-direct.journey.ts` | 2 tests（mock 档；网络契约+坐标断言；结果见下） |
| 回归 | `pytest tests/cartography/{test_g34_print_layout_authoring,test_g34_apply_chain}.py tests/integration/test_pi_g34_print_layout_journey.py tests/unit/tools/test_print_layout_tools_p2_fixes.py tests/cartography/test_g34_direct_authoring.py tests/cartography/test_g34_paper_production.py` | 全绿（WP3 后逐套确认；终验前再全跑） |

### 边界（真实/fixture/mock）

- **真实**：后端 service/mutation CAS/undo/export 编译渲染（rsvg-convert、
  WeasyPrint 真实字节）、SQLite 会话 store、Redis 锁（conftest fakeredis stub，
  与仓库既有测试同口径）、Playwright 真浏览器（mock API 档）。
- **stub**：j53 的 print-layout REST（后端行为由上述 pytest 真实链覆盖，
  两层互补不互替）；Pi 子进程车道沿用既有 `PI_JOURNEY_E2E=1` 显式 opt-in 门
  （本轮未构建 vendor Pi，未跑——如实记录，不冒充）。
- **未跑清单**：`scripts/ci-local.sh` 全量 lane（perf/real-services-smoke/db-migrations
  需要容器/配额）；终验前跑 `--fast`。

## 性能实测（worktree 记录）

- pointermove 纯计算路径（换算+32 组件参考线+吸附）：p95 < 16ms ✅（60fps 预算内）
- guides 收集 32 组件：p95 < 2ms ✅
- 32 组件全帧 diffPlans：p95 < 16ms ✅
- 绝对时序仅在吞吐校准 ≥ 0.2MB/ms 的进程内可信（低于即 SKIP，纪律同 raster-timeline）。

## 终验口径（2026-12-01 补充）

| 门禁 | 命令 | 结果 |
|---|---|---|
| 前端 vitest 全量（本域+i18n 守卫） | `pnpm vitest run lib/print-layout components/workbench/print-layout-{panel,overlay}.test.tsx test/i18n` | **114 passed (16 files)** |
| 前端 tsc | `pnpm exec tsc --noEmit` | 干净（j28 基线失败除外，03 线文件） |
| 前端 eslint（全部触碰文件） | 见 LEDGER | 0 error 0 warning |
| 浏览器旅程 j53 | `playwright test j53` | **2 passed**（拖动→最小 op CAS、Esc、键盘 nudge、草稿预览徽标、导出下载、暗色） |
| 邻近 journey 回归 | `playwright test j16` | 1 passed（studio 改动无副作用） |
| 后端全量本域 | direct_authoring + paper_production + journey + apply_chain + tools | **31 passed** |
| G34 oracle 回归 | print_layout_authoring + pi_journey | **39 passed, 1 env-skip** |
| ruff（本线文件） | `ruff check <本线文件>` | **All checks passed** |
| ruff（repo-wide, ci-local --fast 同命令） | master 同环境同命令 | **基线即红：26 个 ::error 全在他人线既有文件**（lakehouse rs_cube E741、test_r1/r2、tests/unit/lib 等）；本线引入的 2 个 F401 已修，未批量修他人文件（边界纪律） |
| ci-local --fast 其余 lane | eslint/typecheck/vitest | 手动逐一跑过（见上）；脚本在 ruff lane 因基线红提前退出，如实记录 |

**修正记录**：journey 排障发现并修复两个真实产品缺陷（层叠陷阱、指针委托缺失）与一个测试基建缺陷（stub glob 缺 `**`），全部证据与机制写进 DECISIONS/代码注释。

## R1 修复后复验

- 后端 G34 全量（direct_authoring + paper_production + journey + apply_chain + tools + oracle）：**80 passed**（212.2s）
- 前端本域 + i18n：**139 passed / 17 files**
- j54：**2 passed**（Escape 现在同时关闭 modal；旅程验证关闭后可直接重开）
- tsc：干净（j28 既有基线错误除外）
- eslint / ruff（本线文件）：全部通过

## R2 修复后最终门禁

- 后端 G34 + 真实 HTTP 契约：**98 passed**
- 前端本域 + i18n：**170 passed / 17 files**
- j54：**2 passed**
- app tsc 与 test tsc：无本线错误（j28 等既有基线除外）
- eslint / ruff（本线文件）：全部通过

## 最终闭环门禁

- backend：**106 passed**
- frontend：**170 passed / 17 files**
- j54：**2 passed**
- 独立 R2 closure：PASS（无剩余 P0/P1/P2）
