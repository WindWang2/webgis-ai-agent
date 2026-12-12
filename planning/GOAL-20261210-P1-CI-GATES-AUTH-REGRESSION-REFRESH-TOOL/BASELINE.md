# BASELINE ｜ GOAL-20261210-P1-CI-GATES-AUTH-REGRESSION-REFRESH-TOOL

- 实际开工基线：origin/master `6c8d87af5`（2026-12-11 直接 push「补上仍缺的 ft_us 词表、模板旅程定位和编译器导入」）。
- 原目标基线 `19c9039c5` 已前移：新增合并 #2408（raster-heatmap semantics + chengdu showcase）、#2409（live-cartography QA fixes）+ 一次直接 push。按执行协议「若 origin/master 已前移，先重新核对已核对事实」执行重核。
- 分支：`zcode/p1-ci-gates-auth-regression-refresh-tool-20261212-6c8d87af`（后缀随实际基线更新）。

## 重核后的事实（与原目标的差异标注）

| 项 | 原目标（12-10 核对） | 重核结果（12-12，基于 6c8d87af5 + run 48739867459/48739867280） |
|---|---|---|
| 鉴权回归 | 3 路由缺守卫 | **不变**：`atlas_jobs.py:create_atlas_template` / `delete_atlas_template` / `session_model_views.py:import_session_endpoint` 仍红（Backend Tests (2) 实测同一断言） |
| API Contract Gate | scope 矩阵 DRIFT | **变化**：失败步骤变为「Response model + OpenAPI snapshot + field contract + api-docs drift」（api-docs 端点总数 944 vs 实际 932）；scope matrix 步骤因前置失败被 **skip**（修复派生文件后仍须跑 --check） |
| Mypy 棘轮 | 失败 | **不变**：「Mypy Check (allowlist ratchet)」失败 |
| Lockfile Freshness | 失败 | **不变**：「Lockfile Freshness (Backend)」失败 |
| Backend Tests (1)-(6) | 归 P2/P3 | 不变（shard 2 的 `data/tmp_v3_tests/*_calc.tif` FileNotFoundError 仍归 P2，本波不碰） |
| CHANGELOG 0.1.11 | 收录 #2404–#2407（4 合并） | **更新**：`git log --merges --first-parent b89447ec8..origin/master` = **6 个合并**（#2404–#2409） |
| open PR / issues | 0 / 0 | **1 个 open PR #2410**（`fix/local-cartography-routing`，他人/用户另一并行分支，本波不碰不依赖） |
| real-provider nightly | 未 armed（无 LLM_API_KEY secret） | 不变（12-09 P5 实测 `gh secret list` 为空；本波只在 PR body 披露） |

## CI 红灯清单（本波责任面）

1. Backend Tests (2)：`test_mutating_routes_use_auth_enforcing_depends` → WP1
2. API Contract Gate：api-docs 漂移 + scope 矩阵（skip，待派生刷新）→ WP2/WP4
3. Code Quality Check：「Mypy Check (allowlist ratchet)」→ WP6
4. Dependency CVE Audit：「Lockfile Freshness (Backend)」→ WP5
5. Code Quality Check（隐含）：`debt_ratchet.py check` 当前实测红（7 项新增债务）→ WP7
6. capabilities 富化缺口 143 项（12-09 P2 移交）→ WP8

## 本波文件所有权（重申）

`app/api/routes/atlas_jobs.py`（仅 2 路由守卫）、`app/api/routes/session_model_views.py`（仅 1 路由守卫）、`tests/test_api_auth_required.py`、`tests/test_atlas_template_import_auth_guards.py`（新建）、`docs/dev/endpoint-scope-matrix.csv`、`tests/quality/snapshots/**`、`docs/api-docs.md`、`scripts/refresh_derived_artifacts.py`、`requirements.lock`、mypy 棘轮面（pyproject `[tool.mypy] files` + 类型修复）、`scripts/debt_ratchet_baseline.json`、`docs/catalog/execution-catalog/*`、`CHANGELOG.md`、`.goal-loop-ledger.md`、本 planning 目录。
