# BASELINE — GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG

- 基线：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-17 开局实测 `git fetch` + `git rev-parse origin/master`，与任务书快照一致、无前移）
- worktree：`/home/kevin/projects/webgis/wt-20261217-p1`（分支 `zcode/p1-ci-triage-status-cors-changelog-20261217-b828b3f9`，自 origin/master 创建）
- Python：复用主 checkout `.venv`（Python 3.12.15；`pip install -r requirements-dev.txt -c requirements.lock` 退出码 0，全量满足）
- gh：v2.107.0，已认证（WindWang2）

## 开局三读实测（2026-12-17）

- `git log origin/master --first-parent --oneline -8`：顶端 b828b3f90（#2461 qa 视觉闭环 V2）→ d4619a114（#2459）/ 1b33bcadb（#2458）/ 6b45badd3（#2457）/ 9914bf9c5（#2460）/ 4843a6521（#2456）（12-15 波五条，UTC 12-16 03:00–03:43 合入）→ 314a441fa（#2455）。合并区间 `314a441fa..origin/master` = **6 个合并提交**。
- `gh run list --branch master --limit 10`：contract 49756620371（#2461 push）**success**（27h14m56s 跑完）；CI/CD Pipeline 49756620547（#2461 push）**queued**（31h+）；quality-e2e 49809795630（schedule）**queued**；其余 schedule/push 运行已在此前分诊中 cancelled。
- `gh pr list --state open` = **1 条（#2462 feat/qa-open-api-scenes，并行波次，2026-12-17T15:05Z 创建）**；`gh issue list --state open` = 0。任务书「检查时均为 0」的快照已前移为 1 条 open PR（并行 P 波已发车），origin/master 本身未动，按协议不重核对事实表、只如实记录。
- `gh run view`（单次，不 watch）：run 49756620547 jobs 大多 cancelled、`Backend Tests` queued；run 49809795630 四个 job 全 queued——两条头部运行均**未完成**（队列容量问题）。

## 基线门禁实测（WP4 面，2026-12-17）

| 校验 | 命令 | 基线退出码 | 结果 / 处置 |
|---|---|---|---|
| 依赖一致性 | `python scripts/check_dependency_consistency.py` | 0 | 55 个需求全部被钉版满足（lock 重编译后复跑仍 0） |
| pnpm 冻结 | `corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend/） | 0 | Done in 420ms（pnpm v10.34.9）；lockfile 零 diff |
| 派生文件 | `python scripts/refresh_derived_artifacts.py --check` | **1** | 3 项漂移：`frontend-behavior.json`（#2461 加了 `frontend/tests/behavioral/map-behaviors.test.ts` 但从未再生，旧文件是 0 行为空壳）、`RELEASE_READINESS.json`（内嵌现场证据过期）、`lockfile-freshness`（12-15 以来上游 PyPI 发版，时间耦合闸设计语义）→ 按工具打印命令刷新（DEC-4/DEC-5），终态连续两次 exit 0 全 fresh |
| Ruff（改动面） | `ruff check` 本波 4 个 py 文件 | 0 | All checks passed |
| Ruff（全目标） | `ruff check app/ tests/ scripts/ main.py manage.py`（venv 0.17.6 与 CI pin 0.16.8 双跑） | **1** | 唯一违规 DTZ001 @ `tests/unit/python_exec/test_runs_orchestration.py:314`——#2457 合入的 master 基线残留（其 Pipeline 被取消无人看到）；该文件属并行 P3 波 python_exec 占用域，按边界让步不动（DEC-7），归属 P3 清偿；本 PR 改动面 ruff exit 0 |
| OpenAPI 快照 | `pytest tests/quality/test_api_compatibility.py -q` | 0 | 16 passed（连跑后） |
| 字段契约 | `pytest tests/unit/api_contract/test_field_contract.py -q` | 0 | 同上命令合并跑 16 passed |

## 429/CORS 基线（12-15 P1 遗留项 P3-3）

- `app/main.py` L1258（改动前）：`expose_headers=["X-Request-ID", "X-Trace-ID"]`——`Retry-After` / `X-RateLimit-Bucket` 不可被浏览器脚本读取。
- 429 结构化头设置处：`app/main.py` L1149-1152（RateLimitMiddleware，只回显桶面别，不回显含 client_ip 的完整桶名）。
- `expose_headers` 不进 `app.openapi()` 输出（子 agent 实测快照 0 处 expose 字样）→ 快照预期零漂移，契约流程 = 双快照测试 + refresh --check 全绿。
