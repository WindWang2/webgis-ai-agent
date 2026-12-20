# BASELINE — 2026-12-19 夜（worktree `zcode/p1-gate-tail-derived-lock-debt-20261219-d8cd4102`，基线 `origin/master d8cd41025`）

## 开局实测（第一轮）

| 检查 | 命令 | 结果 |
|---|---|---|
| 派生检查 | `python scripts/refresh_derived_artifacts.py --check` | exit 1——漂移只剩 **1 项：lockfile-freshness**（任务书所记 6 项中其余 5 项 RELEASE_READINESS / QUALITY_MANIFEST / CANCELLATION_COVERAGE / DETERMINISM / generated-artifacts.json 已被 12-18 晚合并的 6 个 PR 清零） |
| 生成物账本 | `python scripts/check_generated_staleness.py --check` | exit 2——**脚本无 `--check` 旗标**（默认无旗标即检查）；本波补旗标（DECISIONS D5） |
| Debt Ratchet | `python scripts/debt_ratchet.py check` | exit 1——`except_silent` 总量 358 > 354（decision_log_index +2、pi_native_surface +1、_sandbox_entry +2、runner +1）；`unannotated_defs` series_production 2 > 0、jobs/store 8 > 7、python_exec/runs 1 > 0；`dict_str_any` 9654 > 9526（+128，任务书时点为 9641，其间又 +13）；`god_modules` agent_pi_bridge 5228 > 5164+50、pi_agent_harness 2305 > 2212+50 |
| 锁文件 | `uv pip compile requirements.txt -o /tmp/… && diff -I '^#' …` | exit 1——4 包漂移：cuda-pathfinder 1.10.0→1.10.1、filelock 4.6.2→4.7.0、regex 2026.12.10→2026.12.19、starlette 1.11.0→1.11.1（浮约束上游发新版的纯新鲜度差异；二次重编译仅头部注释不同 = 解析确定） |
| ruff | `ruff check app/ tests/ scripts/ main.py manage.py` | **exit 0（All checks passed）** |
| mypy（allowlist ratchet 等价） | `python -m mypy` | **Success: no issues found in 41 source files**（本机 mypy 2.4.1 vs CI pin 2.3.1，见 DECISIONS D7） |
| 依赖一致性 | `python scripts/check_dependency_consistency.py` | **exit 0**（55 个需求全部被钉版满足） |
| 前端锁文件 | `corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend/） | **exit 0**（pnpm 10.34.9，410ms；pnpm-lock.yaml 零改动） |
| WP1 终态 | `refresh --check` ×2 + `staleness --check` | **exit 0 ×2 + exit 0**（全部派生 fresh；派生 diff 仅账本指纹 3 行 + RELEASE_READINESS 时戳 2 行，产物字节一致） |
| 头部运行 | `gh run list --branch master` | `d8cd41025` 三条（Pipeline 50479554343 / contract 50479554289 / CI Queue Triage 50479554390）全 queued；更早头部的运行已被队首取代（completed/cancelled，R1 语义） |
| 必检名单 | `gh api …/required_status_checks`（只读） | `["Backend Tests", "Frontend Tests", "Code Quality Check", "Security Scan"]`——Security Scan 对应作业已不存在 |
| 开放 PR / issue | `gh pr list --state open` / `gh issue list` | 均 0 |

## WP8 终态复核（收尾轮，四项）

| 检查 | 结果 |
|---|---|
| `ruff check app/ tests/ scripts/ main.py manage.py` | exit 0（All checks passed!） |
| `python -m mypy`（allowlist ratchet 等价命令） | Success: no issues found in 41 source files，exit 0 |
| `python scripts/check_dependency_consistency.py` | OK: requirements 与 lock 一致（55 个需求全部被钉版满足），exit 0 |
| `corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend/） | Done in ~0.4s，exit 0，零文件改动 |
