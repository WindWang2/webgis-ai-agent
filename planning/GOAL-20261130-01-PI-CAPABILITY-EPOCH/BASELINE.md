# BASELINE — GOAL-20261130-01-PI-CAPABILITY-EPOCH

记录时间：2026-11-30 UTC（WP0 执行时实测）

## 仓库状态

- 主仓库：`/home/kevin/projects/webgis/webgis-ai-agent`（bare 核心 + 多 worktree 布局，`.bare` 为 bare 仓库）
- origin/master 快照：`316d8d1590c016150d586059d2f2f9ca004d6266`（`git rev-parse origin/master` @ 2026-11-30 fetch --prune 后）
- 本任务 worktree：`/home/kevin/projects/webgis/webgis-pi-capability-epoch-20261130T154817Z`
- 本任务分支：`zcode/goal-pi-capability-epoch-20261130-20261130T154817Z`（自 `316d8d159` 创建）
- vendor/pi gitlink（origin/master）：`160000 commit fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0 pin，与任务书 pin 一致）
- `.gitmodules`：`vendor/pi` → `https://github.com/earendil-works/pi.git`

## PR / issue 对账（2026-11-30）

- open PR：无（`gh pr list --state open` 返回空）
- open issue：无
- 近期 merged（与 Pi host 相关）：
  - #2298 `zcode/goal-pi-v170-gis-host-20261128` — stable Pi v1.7.0 upgrade + isolated GIS host capabilities
  - #2301 `zcode/goal-pi-evidence-continuity-20261129` — Pi 长任务上下文连续性/可验证续作（continuation checkpoint）
  - #2290 `zcode/goal-pi-adaptive-execution-20261127` — Provider health/attempt/预算
  - #2283 `zcode/goal-pi-native-decision-governance-20261126` — 有界决策辅助、provider-aware schema 卫生
  - #2276 `zcode/goal-pi-native-gis-host-20261125` — reproducible native Pi host + GIS runtime
  - #2280 `feat/pi-next-gis-host-20261124` — 最新版 Pi 与 GIS Agent Host
- 近期 merged（同批其他线方向，2026-11-30）：
  - #2304 raster-cube live window（GOAL-20261129-05）
  - #2303 spatial-query views（GOAL-20261129-02?）
  - #2302 carto actionable acceptance
  - #2300 temporal network accessibility
- 本批五条线（01–05）截至勘察时均无 open PR / open branch。

## 命令与日期

- `git fetch origin --prune`：2026-11-30，成功（master 3e39658b2..316d8d159）
- `git ls-tree origin/master vendor/pi`：`160000 commit fb0fe823…`
- `gh repo view`：visibility=PUBLIC，defaultBranch=master
- 主仓库起始分支：`zcode/docs-showcase-wechat-20261129`（docs 线，与本任务无关，不改动）

## 资源与并发预算

- subagents 上限 3（含评审阶段）；单文件唯一写者
- 编译 `-j4`；pytest xdist ≤ 4；BLAS/OMP 线程 1–2
