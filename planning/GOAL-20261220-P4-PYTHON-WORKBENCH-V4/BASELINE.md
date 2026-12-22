# BASELINE — GOAL-20261220-P4-PYTHON-WORKBENCH-V4

- 基线：origin/master `345d3c4aa`（2026-12-20 夜实测一致；worktree `../wt-20261220-p4`，分支 `zcode/p4-python-workbench-v4-20261220-345d3c4a`）
- 开放 PR：2487（P1 流水线提速）/ 2488（P2 head-green）/ 2489（P3 公开 API 第二批）——均为并行波次产物，占用面与本目标零交集；开放 issue：0
- 旅程最大编号：j92（P3 占 j94、P5 占 j93，本波用 j95）
- ADR 最大编号：0356（P3 用 0357，本波用 **0358**）
- 迁移链单链，最大编号 0126（0125 为领号后跳过空号）；本波新列先经 `scripts/alloc_migration.py` 领号
- 本机环境（实测）：
  - 无 docker daemon、无 postgresql server 包、无 sudo —— 真实 PostGIS 不可本地启动；`migrations/env.py` 原生支持 SQLite batch，迁移验证走 SQLite 全链 + `alloc_migration.py --check` + 模型漂移测试，真实 PostGIS 由 CI db-migrations lane 覆盖（PR body 如实披露）
  - 主仓库 `.venv`（Python 3.12.15，依赖与 requirements.lock 一致）从 worktree cwd 运行时 import 解析到 worktree 代码（已实测 `runs.__file__`）
  - pnpm install --frozen-lockfile 成功
- v3 残余（本波清偿对象）：
  - **R3-2**：进程内 FIFO 队列未出队行只有 15s 租约，多实例被对方清扫器误扫（runs.py `ORPHAN_SWEEP_GRACE_S=15`，心跳仅覆盖已出队行）
  - 单元格流跨整页刷新不恢复（模块缓存只覆盖 tab 切换）
  - 环境声明只检查不产出可复现锁
- 既有测试基线：`pytest tests/unit/python_exec` 181 passed（改动前口径）
