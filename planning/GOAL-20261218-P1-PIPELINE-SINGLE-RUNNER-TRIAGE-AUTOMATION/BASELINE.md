# BASELINE — GOAL-20261218-P1（P1 基础完善：CI 流水线）

- 日期：2026-12-18/19 夜（本机 UTC+8）
- **基线头部（实际）**：`origin/master = fe917e0448215ec6ab0eb578fcb69e9ecb71db50`
  （Merge PR #2471 World Bank SSRF hotfix，2026-12-18T15:55Z）。
  任务书原写 `e0d31b89`，启动时 master 已前移（#2469、#2471 相继合并），
  按协议以实际头部为准；「已核对事实」重新核对结果：
  - 无开放 PR、无开放 issue（#2469、#2470→#2471 均已合并）。
  - 头部三条运行（读取 2026-12-18T16:52Z）：
    Pipeline run 50331978664（pending，0 job 物化）、contract run 50331978771
    （queued）、quality-e2e 不触发 master push（对应 PR run 50331933322 success）。
  - 前一头部 `e0d31b899` 的 Pipeline run 50329322021 run 级仍 queued 但 13 个
    job 已执行（6 失败），contract run 50329322086 success。详见
    `docs/quality/MASTER_CI_STATUS.md` 本波新增节。
- 工作分支：`zcode/p1-pipeline-single-runner-triage-automation-20261218-e0d31b89`
  （worktree `../wt-20261218-p1`）。
- Python 环境：系统 Python 3.14 为 externally-managed，无法按协议全局安装；
  复用主仓库既有 venv（Python 3.12.15，pytest 9.2.0 / ruff 0.17.6 齐备），
  在 worktree 目录内以 `PYTHONPATH`/cwd 隔离运行定向命令。所有目标检查
  （pytest/ruff/mypy/脚本闸）均可在该环境执行，等价满足协议第 1 条意图。

## WP6 六项检查结果（本波实测，退出码）

| # | 检查 | 退出码 | 备注 |
|---|---|---|---|
| 1 | `python scripts/check_dependency_consistency.py` | 待填 | |
| 2 | `corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend） | 待填 | |
| 3 | `ruff check app/ tests/ scripts/ main.py manage.py` | **1（失败）** | 头部既有失败：`tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001`，由 #2469 引入，文件归并行 P3（越界不修，写明归属）；除该项外 0 错误 |
| 4 | Mypy allowlist 棘轮 | 待填 | |
| 5 | `python scripts/debt_ratchet.py check` | 待填 | |
| 6 | （合并项）派生两检查在 WP5 单独验收 | 待填 | |

（WP6 执行后回填；失败项逐条写明归属。）

## 已知既有失败（头部 e0d31b899/fe917e044 实测，非本波引入）

- ruff DTZ001 ×1：`tests/unit/test_job_stale_heartbeat_fence.py:36`（#2469，归 P3）。
- Backend Tests 残余失败 4 类（platform_capabilities 断言、QUALITY_MANIFEST
  过期、chaos_v3 签名、python_exec sandbox 取消码）与制图闭环 1 类
  （atlas 页号）——run 50329322021 实测，归并行 P2/P4（本波零改动）。
