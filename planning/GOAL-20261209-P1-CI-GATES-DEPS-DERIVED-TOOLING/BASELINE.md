# BASELINE — GOAL-20261209-P1（基线 origin/master b89447ec8）

日期：2026-12-10 ｜ 分支：`zcode/p1-ci-gates-deps-derived-tooling-20261209-b89447ec`

## 已核对事实（本机实测，2026-12-10）

- origin/master = `b89447ec8`（#2403），60 个 first-parent 提交前移自 `4a73b6787`。open PR = 0，open issue = 0。
- contract run 48283423621（3.12/3.13）唯一红灯：`tests/quality/test_api_compatibility.py:49` OpenAPI 快照过期，**BREAKING=0**。
- CI/CD Pipeline 48089616145 失败面：API Contract Gate、ADS Source Registry Lint、Lockfile Freshness、Backend 分片 (1)/(3)/(4)/(5)/(6)（归 P2/P3）。
- **前提修正（WP4）**：prompt 假设 lock 已前移 pandas 3.1.2 / dateutil 4.0.0；实测当前树 `requirements.lock` 钉 `pandas==2.3.3`、`python-dateutil==2.9.0.post0`，且 `requirements.txt` 上界已收紧 `<3.0` / `<3`。原因：`c6984df20`（#2393–#2401 修复波）「收回 lock 大版本前移并收紧 pandas/sqlalchemy/dateutil/pypdf 上界」——12-07 P1 的前移引入 backend 与 Cartography flagship 回归，已在 master 收回。WP4 按「当前钉版下的兼容性/健壮性审计」执行。
- Debt Ratchet 基线红灯 4 项（12-07 之后的修复 PR 引入）：
  1. `except_silent` app/core/owner_token_query.py:43（#2395 metrics 吞异常）
  2. `except_silent` app/utils/path.py:111（#2392 路径回退）
  3. `unannotated_defs` app/services/data_fabric/security.py 11 > 10
  4. `god_modules` app/agent_pi_bridge.py 5164→5216（#2394 +60/-8，超出 slack 50 仅 2 行；Pi 面文件，本波禁改）
- 登记类守卫：`.env.example` 缺 `SESSION_MODEL_CATALOG_EXTRA/TOKEN_CAP_MAX/TOKEN_CAP_DEFAULT`；`migrations/env.py` 缺 13 个表模块 import；`app/models/__init__.py` 缺 3 个（design_spec/map_series/spatial_query_view）。
- 生成物账本：`test_ledger_is_current` 报 CONTRACT_DRIFT_REPORT.md 等输入指纹过期。
- Lockfile Freshness / ADS lint 的本地等价命令尚未跑（CI 证据为 48089616145，处于 9 个 fix PR 之前——其红灯可能已被修复波收敛，本地实测为准）。

## 环境

- worktree：`/home/kevin/projects/webgis/wt-20261209-p1`，venv `.venv`（`pip install -r requirements-dev.txt -c requirements.lock`）。
- 系统 python 为 PEP 668 externally-managed（首次 pip install 失败），一律走 worktree `.venv`。
- 并行度 ≤2；pytest 加 `--no-cov`。
