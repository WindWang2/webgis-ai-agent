# BASELINE — GOAL-20261219-P5-PYTHON-WORKBENCH-V3

- 基线：origin/master `d8cd41025`（2026-12-19，实测头部一致；`git log origin/master --first-parent` 首条即 2476 合并）。
- worktree：`../wt-20261219-p5`，分支 `zcode/p5-python-workbench-v3-20261219-d8cd4102`。
- 开放 PR（开局实测）：2478（feat/qa-open-api-batch2）、2479（p1 门禁收尾）、2480（p3 流水线闸门）、2481（p4 出站防护残余）——均为并行波次占用面，与本波文件所有权零交集。开放 issue：0。
- ADR 最大编号：0353 → 本波用 **0354**。旅程最大编号 j90 → 本波用 **j91**。迁移已到 0123 → 本波领号 **0124**（`migrations/.alloc.json` 段位 `zcode/p5-python-workbench-v3-20261219-d8cd4102` 已登记，alloc OK）。
- 上波留白（`planning/GOAL-20261217-P3-PYTHON-WORKBENCH-V2/PR_BODY.md`）：异步运行的三项投影、异步脚本指纹执行时复核、同步取消按钮交互、切页后恢复轮询；残余风险：多进程串行/取消尽力而为。
- 本机无 docker/podman/本地 postgres：迁移链验证沿用 v2 的 **SQLite 方案**（`alembic upgrade head` + `alembic heads` + alloc check）；真 PostGIS 由 CI db-migrations lane 覆盖。
- venv：worktree 内 `.venv`（requirements-dev.txt -c requirements.lock 安装成功）。前端 pnpm install --frozen-lockfile 成功。
- 可复用面实测：`packaging==26.4` 在 requirements.lock（WP4 版本比较用）；transport.ts `apiFetch` 已有 `onResponse` 回调（WP6 同步取消读响应头，无需改 transport）；出版物链与 Redis 基础设施待 subagent-2 结论。
