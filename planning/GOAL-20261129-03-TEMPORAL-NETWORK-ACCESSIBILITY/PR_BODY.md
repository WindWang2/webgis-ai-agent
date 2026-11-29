# PR 草稿 — GOAL-20261129-03（最终版在 R3 后回填）

标题：`feat(network): 时变交通网络、公共服务可达性与供需分析 Harness (GOAL-20261129-03)`

## 用户旅程（真实交付）

1. **J1 合成公交时刻**（tests/test_temporal_journeys.py::TestJ1SyntheticTimetable，13 passed 之一）
   - 8:00 出发乘 1A 快线 8:12 到达；8:20 出发 1A 已走 → earliest-arrival 切换纯步行（时变最优路线切换的显式证据）
   - 错过 1A（8:07 出发）→ 等 1B → 8:42 到（候车如实分解）；跨午夜 N1（24:40→25:10）可乘；C 站换乘候车显式
2. **J2 成都学校/医疗（合成数据，显式标注 synthetic）**
   - 8 需求点 15/30 分钟覆盖手算一致；日间诊所/夜间门诊营业切换服务与压力（0.2 vs 2/6）；transit 窗口错过末班覆盖 100%→0%
3. **UI 手动路径**：analysis 面板 → 时变子面板 → 选会话线图层 → 输入起终点/出发时刻 → 计算路径（legs 表 + 候车分解）→ 导出 GeoJSON（含完整时间条件）
4. **Pi 入口**：network_temporal_route / network_temporal_accessibility / network_temporal_inspect 经 ToolRegistry（tier=2 domains=["network"]），与 UI 同一执行服务
5. **J4 对抗**：非法 GTFS zip、non-FIFO τ 曲线、150×100 超规模闸、跨会话执行键隔离、取消终态 —— 全 typed 拒绝/诚实终态

## 基线/最终

- BASE_SHA: 5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7（= origin/master @ 审计时刻，#2299 后）
- Pi pin: fb0fe823539f6d04850f6e34748c01f01f212e1f（vendor/pi 子模块只读）
- HEAD: <R3 后回填>
- worktree: /home/kevin/projects/webgis/webgis-temporal-network-20261129T140122Z

## 文件清单（33 文件 +6107 行，详见 git diff --stat）

- 新增：app/services/network/temporal/（models/errors/gtfs_import/td_dijkstra/csa/routing/accessibility/cache_keys/batch/contracts/__init__）、app/tools/temporal_network_tools.py、frontend/lib/api/temporal-network.ts(+test)、frontend/components/network/temporal-network-panel.tsx(+test)、frontend/messages/{zh-CN,en-US}/temporalNetwork.json、tests/unit/test_temporal_*.py(7) + tests/unit/temporal_gtfs_fixture.py + tests/test_temporal_journeys.py、docs/adr/0307、planning/GOAL-20261129-03-*/
- 加性接线：app/tools/__init__.py(+2 行)、app/services/spatial_tasks.py(+run_temporal_accessibility 任务)、app/lib/gis/algorithms/network.py(+3 算法)、app/lib/gis/capabilities/network.py(+3 能力)、frontend/lib/i18n/messages.ts(+4 行)、frontend/components/layout/context-panel.tsx(+8 行)

## 非目标

- 实时交通/晚点（GTFS-RT）——计划时刻表语义；步行速度当日恒定（显式边界）
- 容量分配求解（仍是 allocation 域 MILP；本线供给压力仅 informational）
- 其他四线（Pi host/查询视图/制图验收/栅格）不触碰

## 兼容/迁移/回退

- 无 schema/迁移变更；静态网络 API/算法行为零改动（基线 96 passed 复验）
- 未列时变 profile 的边回退静态 travel_time_s（逐字既有语义）
- 回退 = 删除新增文件 + 还原 6 处加性接线

## 测试命令与结果（venv=worktree/.venv，env 契约见 TESTS.md）

| 门禁 | 命令 | 结果 |
|---|---|---|
| 本线后端 | pytest tests/unit/test_temporal_*.py tests/test_temporal_journeys.py --no-cov -q | 107+13 passed（实际 9+1 文件 120） |
| 静态回归 | pytest tests/test_network*.py tests/unit/test_network_analyst.py 等 | 54 passed（行为不变） |
| ruff | ruff check app/services/network/temporal/ app/tools/temporal_network_tools.py 等 | 0 错 |
| 工具 conformance | scripts/check_tool_capability_conformance.py | 本线 3 工具 pass（总数 345→348 pass；14 fail 全为他线基线遗留） |
| descriptor coverage | scripts/check_tool_descriptor_coverage.py | capabilities 闸 FAIL——**基线既有**（master 80%<95%；主 worktree 实测） |
| 前端 vitest（本线） | vitest run temporal-network* | 9 passed |
| 前端 lint/typecheck（本线文件） | eslint + tsc | 0 错（typecheck 仅剩 outbox.test.ts 基线错，非本线文件） |
| next build | pnpm run build | <回填> |
| 全量 vitest | test:ci | 13 failed/696 passed——失败全为基线（map-panel 族/geoai/carto-ir 在主 worktree 逐一复现） |

CI not_waited（按仓库纪律不等待线上 CI）。

## Review 轮次

- R1 独立审查（角色 C，未参与实现）：<回填裁决与发现计数>
- R2 复审：<回填>；R3 终审：<回填>

## 残留风险

- capabilities 覆盖闸与若干 map-panel 前端测试为共享基线故障（主 worktree 复验仍在），不阻塞本线合并但不由本 PR 修复
- J3 真 Pi+浏览器旅程：<回填 not_run/blocked/证据>
