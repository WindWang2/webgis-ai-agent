# PLAN — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

任务书五个工作包，顺序执行；全程构建节流（中间过程零完整构建、只跑定向命令、单命令 ≤10 分钟；完整构建 0 次、全量测试 ≤1 次）。

## WP1 Schemathesis 限流红灯（测试侧）
1. 复现：`pytest tests/unit/api_contract/test_schemathesis.py -q`（CI 同口径，`JWT_SECRET_KEY=ci-contract-lane-secret`）→ 预期 429 红。
2. 修复：沿用 `tests/test_auth_routes.py:44` 的 `_NoOpLimiter` 惯例——autouse 夹具把 `app.core.rate_limiter._rate_limiter` 单例替换为恒放行桩（`get_rate_limiter` 对非 MemoryRateLimiter 早退，rate_limiter.py:259，一处替换覆盖中间件 main.py:1092 与各路由按值导入入口）；旁路失败登录渐进延迟（`app.api.routes.auth.record_login_failure` → 记账保真、延迟归零），防 429 红换 timeout 红。中间件不摘（`tests/test_main.py` 契约断言）。模糊测试内加探针断言：`denials == 0`（全路径）+ `consults > 0`（非豁免路径，`/api/v1/health/live` 在 `RATE_LIMIT_EXEMPT_PATHS` 前短路）。
3. 不动 `app/main.py` / `app/core/rate_limiter.py` / OpenAPI 文档。
4. 验证：该文件通过（跑两遍）+ `git diff origin/master...HEAD -- app/main.py app/core/rate_limiter.py` 为空。

## WP2 派生文件刷新
1. `gh workflow run derived-artifacts-refresh.yml --ref master` → run 49317149607；后台 60s 间隔轮询（只看该 run），30 分钟窗口。
2. 成功推分支 `chore/derived-artifacts-refresh-<run_number>`：`git fetch` + `git merge --no-ff`（提交信息注明来源 run）；`requirements.lock` 差异一律还原。
3. 排队超 30 分钟或失败：本地 `python scripts/refresh_derived_artifacts.py`，只提交生成物，lock 还原。
4. 验证：`python scripts/refresh_derived_artifacts.py --check` 退出码 0（lockfile-freshness 按既有结论记录）。

## WP3 已修项定向复核（各一次，失败原样记录不修）
1. `python scripts/alloc_migration.py --check`
2. `pytest tests/test_ci_workflow_governance_contract.py -q`
3. `pytest tests/test_model_metadata_registration.py -q`
4. `pytest tests/unit/test_model_catalog_drift_check.py -q`
5. `pytest tests/test_adr_numbering.py -q`

## WP4 CHANGELOG 0.1.14 与台账补账
1. `CHANGELOG.md` 新增 `## [0.1.14] - 2026-12-14`，收录 `git log --merges --first-parent 029fc4c79..origin/master` 的 3 个合并（#2440/#2439/#2438），沿 0.1.13 分组格式；条目数 = 3。
2. `.goal-loop-ledger.md` 为 `GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK`（PR #2440，merge 2026-12-14T00:40Z）追加 1 行完结记录（补账节，只追加）。

## WP5 收尾终验（唯一一次全量类检查）
`python scripts/refresh_derived_artifacts.py --check`；`pytest tests/quality/test_generated_artifact_graph.py tests/quality/test_quality_manifest_gate.py -q`。

## 收尾
独立 review（1 个只读对抗 review subagent）→ 清偿 P0/P1 → `git fetch && git rebase origin/master` → 重跑 Source gates 代表项（file_budget --strict 等定向脚本）→ push → `gh pr create`（PR body 按 docs/dev/pr-body-template.md，写明「合并顺序：本 PR 最先」）→ 不合并、不等线上 CI。

## 文件所有权（越界即不合格）
只动：`tests/unit/api_contract/test_schemathesis.py`、派生文件（`docs/quality/**`、`docs/integration/RELEASE_READINESS.*`、`tests/quality/snapshots/*`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`）、`CHANGELOG.md`、`.goal-loop-ledger.md`、本 planning 目录。不碰 P2–P5 占用面（chat portable_session/prompt、年鉴 local_yearbook/local_cartography、数据访问适配器/地形/瓦片/FAISS/manage.py/GeoAI 前端、session_fork/continuation_checkpoint/session_cancellation/agent_pi_bridge/harness settle）。
