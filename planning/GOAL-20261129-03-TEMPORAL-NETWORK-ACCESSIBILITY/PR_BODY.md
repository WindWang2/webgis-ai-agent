# PR 正文（终稿）

标题：`feat(network): 时变交通网络、公共服务可达性与供需分析 Harness (GOAL-20261129-03)`

## 概述

为 `app/services/network/` 新增时变子层（GOAL 五线之 03）：出发时间/服务时间决定网络通达性——GTFS 最小导入、分时道路成本（可证明 FIFO）、精确 earliest-arrival 求解（time-dependent Dijkstra + CSA）、多模式步行接驳、多窗口可达性/供需（三指标分离）、durable 批量与时间敏感 cache、ToolRegistry 三工具（Pi/UI 同入口）、前端时变面板。静态网络层行为零改动。

## 用户旅程（真实证据）

1. **J1 合成公交时刻**（`tests/test_temporal_journeys.py::TestJ1SyntheticTimetable`）：8:00 出发乘 1A 快线 8:12 到；8:20 出发 earliest-arrival **切换纯步行**（时变最优路线切换）；8:07 出发错过 1A → 候车 1B → 8:42 到（候车如实分解）；跨午夜 N1（24:40→25:10）可乘；C 站换乘总候车 **840s 数值锚**逐段核对。
2. **J2 成都学校/医疗（合成，显式 `synthetic` 标注）**：8 需求点 15/30 分钟覆盖手算一致；日间诊所/夜间门诊营业切换服务与压力（0.2 vs 2/6）；transit 窗口错过末班覆盖 100%→0%；分区数字与总量逐项一致。
3. **UI 手动路径**（`frontend/e2e/journeys/j20-network-temporal.journey.ts`，真实 Next+Chromium 已跑通）：analysis tab → 时变面板 → 选会话线图层 → 出发时刻/模式/半径/换乘上限 → 计算 → legs 表（候车分解）→ 导出 GeoJSON（含服务日/时区/钟面秒/分解/口径注记）。
4. **Pi 工具面**：`network_temporal_inspect/route/accessibility` 经 ToolRegistry tier=2 domains=["network"]，capability+algorithm 双注册；**dispatch 级测试钉住全参数面**（R1-P0 回归）；无 GTFS 时 route 退化为纯步行（仍是路网时间）。
5. **J4 对抗**：非法 GTFS zip、non-FIFO τ 曲线（含绕回）、frequencies/transfers 语义表、150×100 超规模闸（先拒绝后物化）、跨会话执行键隔离、**跨路网执行键隔离**、取消终态。

## 基线/最终

- BASE_SHA: `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（= origin/master @ 审计与 PR 时刻，两次 fetch 复核无漂移）
- Pi pin: `fb0fe823539f6d04850f6e34748c01f01f212e1f`（vendor/pi 只读）
- HEAD: 最终 commit（含 R3 残余 P3 闭环：raster 误伤还原/语义表钉子×3/guidance helper；SHA 见 git log 与 PR）
- Worktree: `/home/kevin/projects/webgis/webgis-temporal-network-20261129T140122Z`
- Branch: `zcode/goal-temporal-network-accessibility-20261129-20261129T140122Z`

## 实际文件

新增：`app/services/network/temporal/`（models/errors/gtfs_import/td_dijkstra/csa/routing/accessibility/cache_keys/batch/contracts/`__init__`）、`app/tools/temporal_network_tools.py`、`frontend/lib/api/temporal-network.ts`(+test)、`frontend/components/network/temporal-network-panel.tsx`(+test)、`frontend/messages/{zh-CN,en-US}/temporalNetwork.json`、`tests/unit/test_temporal_*.py`×7 + fixture + `tests/test_temporal_journeys.py`、`docs/adr/0307`、`planning/GOAL-20261129-03-*/`、`frontend/e2e/journeys/j20-network-temporal.journey.ts`。
加性接线：`app/tools/__init__.py`(+3 行)、`app/services/spatial_tasks.py`(+run_temporal_accessibility)、`app/lib/gis/algorithms/network.py`(+3 算法)、`app/lib/gis/capabilities/network.py`(+3 能力)、`frontend/lib/i18n/messages.ts`(+5 行)、`frontend/components/layout/context-panel.tsx`(+2 处面板挂载)。

## 非目标

实时交通/晚点（GTFS-RT）；容量分配求解（allocation 域 MILP；本线供给压力仅 informational）；其他四线（Pi host/持久查询视图/制图验收/栅格）零触碰。

## 兼容/迁移/回退

无 schema/迁移变更；静态 network API/算法/工具行为零改动（基线 96 passed + 54 passed 双重复验）；未列时变 profile 的边回退静态 `travel_time_s` 逐字不变；回退 = 删除新增文件 + 还原 6 处加性接线。

## 测试命令与结果（venv=worktree/.venv；env：OMP=1, JWT/ENV/LLM_API_KEY 测试契约值）

| 门禁 | 命令 | 结果 |
|---|---|---|
| 本线后端全量 | `pytest tests/unit/test_temporal_*.py tests/test_temporal_journeys.py --no-cov -q` | **134 passed**（0 skip/xfail；含 R3 钉子） |
| 静态回归 | `pytest tests/test_network.py tests/test_network_temporal_harness.py tests/unit/test_network_*.py --no-cov -q` | 145 passed（131+14 同命令实跑，行为不变） |
| ruff | `ruff check app/services/network/temporal/ app/tools/temporal_network_tools.py tests/...` | All checks passed |
| mypy | `python -m mypy` | Success（38 files） |
| import boundaries | `scripts/check_import_boundaries.py` | OK |
| next build | `pnpm run build` | exit 0 |
| 工具 conformance | `scripts/check_tool_capability_conformance.py` | 本线 3 工具 pass（总数 345→348；14 fail 全为他线基线遗留） |
| descriptor coverage | 同脚本 | capabilities 闸 FAIL——**基线既有**（主 worktree 80%<95% 复现；本线 3 工具已声明 capabilities） |
| 前端 vitest | `vitest run temporal-network*` | 9 passed；key-completeness 本线 0 缺失（剩 publication.author.copy 为基线既有） |
| eslint/tsc（本线文件） | eslint --max-warnings 0 / typecheck | 0 错 0 警 |
| E2E j20 | `playwright test e2e/journeys/j20-network-temporal.journey.ts` | mock 档 **passed**（真实 Next+Chromium）；real-Pi 档显式 skip（not_run） |
| 全量 vitest | `test:ci` | 13 failed/696 passed——失败全为基线（map-panel 族/geoai/carto-ir 主 worktree 逐一复现） |
| debt_ratchet / dependency-bounds | 同名脚本 | FAIL——**基线既有**（主 worktree 同 FAIL） |
| j15 共享回归 | playwright j15 mock | passed（本线改动无破坏） |

CI not_waited（仓库纪律）。所有门禁数字可在 `planning/GOAL-20261129-03-*/TESTS.md` 对照基线复现。

## 科学口径（R1/R2 独立审计后定稿）

- 道路 FIFO：分段常速窗口以**入口等待包络** `exit(t)=min_{t'≥t}(t'+L/v(t'))`（等待候选逐点单调 → min 单调，可证明；R2-P1 补齐"所在正速窗结束"候选后实现=声明）；τ 曲线构造期证明 `1+dτ/dt≥0` + 绕回 `τ(86400)≤τ(0)`。oracle = 结构独立的逐秒时间展开图对拍 + 手算锚 + 边界/绕回回归。
- 公交 CSA：连接按出发序单遍扫描，leg 分层支持换乘上限，重登乘时刻单调性论证；oracle = (stop,t) 时间展开 Dijkstra 对拍（无约束档）+ 手算（错班/换乘/跨午夜/中途登乘）。
- 三指标分离：覆盖（开放且容量>0，按**到达时刻**评估）/可达机会（地理可到，不看开放容量）/供给压力（被达权重/出发时刻容量，informational）—— 双口径在 metric_definitions 显式声明。
- cache：执行键含网络/时刻表指纹+departure/timezone/服务日/约束/算法版本（跨路网/跨时刻/异时**均不复用**，DB 实证钉子）。
- 诚实边界：步行速度当日恒定；无实时交通/晚点模型；GTFS 插值时刻/语义外表 typed 拒绝不猜测。

## Review 轮次

- **R1**（角色 C 独立终审，未参与实现）：blocked —— P0×1 + P1×3 + P2×4 + P3×9 → 全部闭环（REVIEW_R1.md 含逐条对照与钉子测试）
- **R2**：mergeable-after-fixes —— 残余 P1×1（包络候选）+ P3×5 → 全部闭环（REVIEW_R2.md）
- **R3**：mergeable（FIFO 探针 A/B/绕回全 0 违例；残余 P3×3 已在合并前闭环——见 REVIEW_R3.md）

## 残留风险

- J3 real-Pi 浏览器档 **not_run**（开发机无 Redis/Celery/Pi rpc 栈；nightly real lane 契约）。已覆盖：dispatch 级工具旅程（与 /chat/tools/execute 同路径）+ j20 mock 浏览器旅程（真实 UI 渲染/交互）+ j15 共享回归（无破坏）。合并后 nightly real 档可补全链路证据。
- 共享基线故障（主 worktree 复验仍在，非本线引入、本线不修）：capabilities 覆盖闸、map-panel 前端测试族、publication.author.copy 缺键、SSE 词表红、meta-contract 2 项、debt_ratchet/dependency-bounds。
