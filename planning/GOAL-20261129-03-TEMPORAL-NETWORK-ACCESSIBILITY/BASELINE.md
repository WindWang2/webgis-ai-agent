# BASELINE — GOAL-20261129-03｜时变交通网络、公共服务可达性与供需分析 Harness

- 启动时间: 2026-11-29 (UTC)，审计时刻 14:01 UTC
- 主仓: https://github.com/WindWang2/webgis-ai-agent
- origin/master @ 审计时刻: `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（Merge PR #2299 docs(showcase)）
- 与规划参考快照一致（快照亦为 5c3d95a4f / #2299），无需重排
- vendor/pi pin: `fb0fe823539f6d04850f6e34748c01f01f212e1f`（Pi v1.7.0，gitlink；本线不修改 vendor/pi）
- 分支: `zcode/goal-temporal-network-accessibility-20261129-20261129T140122Z`
- Worktree: `/home/kevin/projects/webgis/webgis-temporal-network-20261129T140122Z`（仓库外独立目录）
- BASE_SHA: `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`

## PR / issue 审计

- `gh pr list --state open` = **空**（0 个 open PR，2026-11-29T14:0x UTC 实查）
- 全量 PR 列表（limit 100）已拉取；最近合并：#2299 (docs showcase), #2298 (pi-v170-gis-host GOAL-20261128-01), #2297 (contextual-view-history GOAL-20261128-04), #2296 (exact-partition-compute GOAL-20261128-05), #2295 (cartographic-acceptance GOAL-20261128-03)
- 历史 PR 中无 network / temporal / transit / GTFS / accessibility 主题标题命中（grep 实查 0 命中）→ 本线工作包无在途重复
- open issues: **空**（gh issue list --state open 实查 0 条）

## 并行线占用确认（五线分工）

- 01 Pi host / turn-context / vendor 兼容 → #2298 已合并（GOAL-20261128-01 完成）
- 02 持久空间查询视图 → 未在本仓 PR 标题中发现在途（快照时刻无）
- 03 本线：network 时变分析 → **app/services/network/ 时间子模块 + temporal tools**
- 04 制图验收修复/成图反馈 → #2295 已合并（GOAL-20261128-03）
- 05 多维栅格动态窗口 → 未在本仓 PR 标题中发现在途（快照时刻无）
- 其他 worktree（git worktree list 共 26 个）均属其他 goal/feat 线，本线不触碰

## 环境记录

- 平台: linux 7.3.6-1-cachyos x64
- 仓库根（用户主 worktree）: /home/kevin/projects/webgis/webgis-ai-agent（分支 zcode/docs-showcase-wechat-20261129，clean，不触碰）
- 任务 venv: `<worktree>/.venv`（python 3.12，requirements.lock + requirements-dev.txt 冻结安装）
- 测试资源约束: 编译 `-j4` 上限（默认 `-j2`）；OMP/OPENBLAS/MKL_NUM_THREADS=1；pytest 按 lane 分组串行；同机五线合计 CPU ≤ 4
- CI 策略: 不等待线上 CI，不触发/rerun workflow；本地门禁用 `scripts/ci-local.sh`（--fast / 分 lane）

## 历史披露项重验状态（待当前 HEAD 复验）

| 披露来源 | 披露内容 | 本线处理 |
|---|---|---|
| #2298 正文 | manifest strict 模式 14 条 dangling、SSE 词表漂移、j15 deferred tool、J2 未证明专题图/图例 | 基线阶段在当前 HEAD 复验，仅当阻塞本线时做所有权内最小修复 |
| #2299 正文 | 必需 CI 在其基线上失败 | 同上；记录 evidence，不关闭 guard 刷绿 |

## 能力现状（初判，待 Explore 报告 + 实读修正）

- `app/services/network/` 已有 routing / od_matrix / facility / service_area / accessibility / allocation / vrp / centrality / routing_overlay / snapping / engine / graph_builder / contracts / models / interaction / scale_guard
- 已知 `NetworkAccessibilityService` 含 E2SFCA 分带；allocation 含 MILP guard
- `TravelProfile` 有 walking/driving/cycling/transit 等名称；据侦察 transit 疑似静态速度标签，**无时刻表**（gtfs/timetable/schedule 全仓侦察无命中——待全文复核后裁决）
- 判定细节见 DECISIONS.md；逐条 implemented/partial/absent 标注见 PLAN.md
