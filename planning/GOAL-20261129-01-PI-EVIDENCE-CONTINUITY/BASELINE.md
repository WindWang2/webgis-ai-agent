# BASELINE — GOAL-20261129-01｜Pi 原生 GIS 长任务上下文连续性与可验证续作 Harness

> 记录时间：2026-11-29（UTC 14:01 创建 worktree）。每次执行先复核，不盲信本文件。

## 仓库与分支

- 仓库：`https://github.com/WindWang2/webgis-ai-agent`（origin）
- 本线 worktree（仓库外独立目录）：`/home/kevin/projects/webgis/webgis-pi-evidence-continuity-20261129-20261129T140105Z`
- 本线分支：`zcode/goal-pi-evidence-continuity-20261129-20261129T140105Z`（唯一后缀 `20261129T140105Z`，已 unset upstream，不会误推 master）
- **BASE_SHA**：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（origin/master，2026-11-29 fetch 后 rev-parse；最后合并 PR #2299）
- 主仓 checkout（用户 worktree）：`/home/kevin/projects/webgis/webgis-ai-agent`，分支 `zcode/docs-showcase-wechat-20261129`（= #2299 已合并，内容与 master 一致），clean，**不在其中操作**

## Pi vendor pin

- `vendor/pi` gitlink：`fb0fe823539f6d04850f6e34748c01f01f212e1f` = tag **v1.7.0**（lightweight tag，published 2026-11-27T17:01:43Z）
- mode 160000 已核验（`git ls-tree origin/master vendor/pi`）
- floor：`PI_MIN_VENDOR_TAG = v1.5.1`（pin/floor 解耦）
- 本线无新 stable 或无必要兼容改动时 **pin 必须保持不动**（WP1 重新实证最新 stable）

## 启动审计结果（2026-11-29）

- `gh pr list --state all --limit 30`：#2270–#2299 全部 MERGED；**open = 0**
- 远端分支 grep `continuity|evidence|resume|continuation`：无命中 → 本线无在途重复工作
- 相邻已合并线（去重边界）：
  - #2298（GOAL-20261128-01）：Pi v1.7.0 升级 + models.json typed 诊断 + `--agent-dir` 探针（C25/C26）
  - #2290（GOAL-20261127-01）：provider-aware 路由/attempt/预算投影（`get_session_stats` 首次消费）
  - #2297（GOAL-20261128-04）：grounded view history（本线只经公开投影消费）
  - #2295（GOAL-20261128-03）：制图验收 harness（04 线领域，本线不做）
- 历史披露需在当前 HEAD 重验（不直接认定仍存在）：
  - #2298：manifest strict 模式 14 条 capability_id_dangling；SSE 词表漂移；j15 deferred tool；J2 专题图/图例未证明
  - #2299：必需 CI 在其基线失败（历史报告）

## 环境与资源

- OS：CachyOS（linux 7.3.6-1-cachyos x64）；shell zsh
- node：见 `scripts/build-vendor-pi.sh` 门禁（≥22.19）；vendor 构建经 `npm ci`（root lockfile）
- Python：3.13 约定（`pi_rpc_client` 类型注解）
- 编译/测试并行上限：`-j4`（默认 `-j2`）；pytest 前端测试 1–2 workers、E2E 1 worker；`OMP_NUM_THREADS=1` 等单线程 BLAS 约定
- 跨线资源协调：五线共用同机；重任务前用 OS 文件锁（`flock /tmp/webgis-goal-build.lock`）限制全机重任务 CPU 合计 ≤4

## 上游版本事实（WP1 将复核）

- v1.7.0 release：https://github.com/earendil-works/pi/releases/tag/v1.7.0（2026-11-27）
- v1.7.0 与本线相关已记账能力：C23 manual compact wire 契约（compaction_start/end + summary/tokensBefore/estimatedTokensAfter；keepRecentTokens 20k 尾部保留）；C24 provider 失败/重试可观测；`get_session_stats` RPC；模型切换仅 turn 边界
- v1.7.0 明确不可搬入 Web：OSC 7577 program resume（terminal-only）；prompt caching 无 usage 字段证据 → 报 unknown
