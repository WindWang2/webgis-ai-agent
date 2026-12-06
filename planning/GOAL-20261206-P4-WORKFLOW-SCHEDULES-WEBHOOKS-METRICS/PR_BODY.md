# PR BODY — p4: 工作流调度与触发（ADR-0331）

> 按 `docs/dev/pr-body-template.md` 字段集；提交时以 `--body-file` 使用（本文件即草稿）。

## 概述

为工作流运行时补齐「何时运行、由谁触发、跑得怎样」：

1. **定时调度器**：`workflow_schedules` 表（cron/interval + IANA 时区 + misfire 策略 skip/run_once）+ `schedules.py`——SKIP LOCKED 两阶段 tick（锁内认领快进、锁外触发），复用 `WorkflowEngine.execute_workflow_run` 创建 run（不建第二调度器）；lifespan 周期循环 + Celery 任务包装（同一 tick 语义）；REST CRUD + pause/resume/run-now。
2. **Webhook 触发**：`workflow_webhook_hooks`（token/secret 只存 SHA-256 摘要）+ `workflow_webhook_deliveries`（delivery id 唯一约束 = 防重放台账）；`POST /api/v1/hooks/workflows/{token}` 免登录（签名即凭证）：HMAC-SHA256（**摘要即密钥**）+ ±300s 时间窗 + 重放 409；202 + run_id。
3. **模板行执行治理**（统一三入口）：POST run / 调度 / webhook 对模板行一律 typed 409 `template_requires_instantiation` + 实例化端点提示（ADR-0324 评审残余收口）。
4. **对比 peer 分页 + 搜索**：`GET /projects/{p}/runs` 加 `q`（run id 前缀 / workflow 名，LIKE 转义）与 `status` 过滤；前端 ComparePanel 搜索框 + 「加载更多候选」（评审残余收口）。
5. **运行指标面板**：`workflow_run_metrics` 窗口聚合（run_count/成功率/p50/p95/复用命中率=指纹重复代理/失败原因分布，数据不足诚实 null）+ `GET …/workflows/{w}/metrics`；前端「调度 / 指标」标签组（原生 SVG 条形零依赖、`role="img"` 文字摘要、键盘可达 tablist）。

**ADR**: `docs/adr/0331-workflow-schedules-webhooks-metrics.md`（Status: 已实现）；CONTEXT.md「Workflow & WorkflowRun」条目已补调度/Webhook/指标；UBIQUITOUS_LANGUAGE.md 补「工作流调度 / Webhook 钩子」两词。

## 迁移

`0115_workflow_schedules_hooks_deliveries`（down_revision=`0114_workflow_package_project_scope`）：三表合一，纯 `op.create_table`（0110 幂等模板，`_table_exists` 守卫），无 ALTER TABLE、无方言分支。实测：`alembic upgrade head` 成功、`alembic heads` 恰 1、三表存在。

## 验收证据（逐条对应任务书 Oracle）

| 验收项 | 命令 | 结果 |
|---|---|---|
| 后端用例 | `pytest tests/unit/workflow_runtime --no-cov -q` | **476 passed**（新增 44：schedules 18 / hooks 14 / metrics 5 / 治理 3 / 分页 4；含 SKIP LOCKED 双事务并发只触发一次 + PG 语句结构断言 + review 回归 3） |
| 迁移 | `alembic upgrade head && alembic heads` | upgrade 成功；heads = `0115_…(head)` 恰 1；三表实测存在 |
| 迁移两测试 | `pytest tests/test_deploy_migration_wiring.py tests/test_sqlite_fk_noop_contract.py -q` | passed |
| Webhook 矩阵 | 见 test_p4_webhooks.py | 正确签名 202 / 错签 401 / 过期 403 / 重放 409（含**换 delivery id 重放同一签名仍 409** 与**无 id 服务端派生重放 409**——review P1-1 回归）/ 禁用 403 / token 无 404 / 畸形头 401 / 超限 413（流式截断） |
| 模板行治理 | 见 test_p4_governance_pagination.py | POST run → 409 + `instantiate_endpoint` 提示；调度/webhook 同口径 |
| 契约 | `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`；`API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py`；`pytest tests/unit/api_contract -q --ignore=…schemathesis.py`；`pytest tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py -q` | 快照已按标准命令重生成；**BREAKING=0（纯加性）**；contract/drift/matrix 全绿（16+47 passed） |
| 前端 vitest | `pnpm run test:ci --maxWorkers=2` | 两遍通过（新增 28：SchedulePanel 7 / MetricsPanel 5 / schedules+治理纯函数 10 / tabs 键盘 3 / 对比搜索分页 2 + 既有关键字测试扩展 1） |
| key-completeness | `pnpm vitest run test/i18n/key-completeness.test.ts` | 10 passed（`workflowSchedule` 命名空间 zh-CN/en-US 同键集） |
| Playwright | `playwright test --project=journeys --grep journey-64` | j64 通过：创建调度 → 立即运行 → 指标 run_count 0→1（`J64_MOCK_MEASUREMENTS {"schedulesCreated":1,"runNowCount":1,"metricRunCount":1}`） |
| lint/typecheck/build | `pnpm run lint` / `pnpm run typecheck` / `pnpm run build` | 全部退出码 0（build 终验一次，见 LEDGER） |
| `: any` | `rg -n ": any" frontend/components/workflow frontend/lib/workflow` | 0 命中 |
| ruff | `ruff check --output-format=github app/ tests/ scripts/ main.py manage.py`（ruff==0.16.8，与 CI 逐字一致） | All checks passed |
| 文件边界 | `git diff --name-only origin/master...HEAD` | 不含 frontend/package.json、pnpm-lock.yaml、eslint.config.mjs、playwright.config.ts、`workflow_runtime/{reuse,fingerprints}.py`、CHANGELOG.md、.github/**、atlas/Pi/P5 面 |

## 截图

Playwright 运行产物（失败才留 screenshot/video，j64 通过故无失败截图；面板结构以 journey 断言与 vitest 快照为证）：
`frontend/test-results/e2e/journeys-j64-…/`（trace 仅失败保留）。
人工复核入口：工作流详情侧栏 → 「调度 / 指标」标签组（`frontend/components/sidebar/workflow/schedule-metrics-tabs.tsx`）。

## 与并行波次的重叠（详见 planning DEDUP_MATRIX.md）

- **P1（PR #2365）**：`app/api/routes/project.py`（P1 触及该文件其他区段；本目标改 POST run 守卫 :401 与 list_runs :443 两区段）+ **派生快照**（`tests/quality/snapshots/{openapi.json,api_contract_fields.json}`、`docs/dev/endpoint-scope-matrix.csv`、`docs/api-docs.md`——均为加性重生成，BREAKING=0）。
- **scope 矩阵漂移披露**：重生成含 1 行非本目标加性行 `POST,/api/v1/atlas/jobs/preview-grid,gis:write,N,N`（master 既有路由未登记；生成器全量枚举的权威结果，保留）。
- **P3（PR #2366）**：`frontend/e2e/helpers/registry.ts`（P3 触及 j65 行；本目标仅在末尾追加 j64 一行）。
- **P2**：`workflow_runtime/{reuse,fingerprints}.py` 本目标零触碰（只读）。

## CHANGELOG 条目（草稿，供 P1 汇总合入——本目标不改 CHANGELOG.md）

```markdown
### Added（工作流运行时，ADR-0331）
- 定时调度器：`workflow_schedules` 表 + `POST/GET/PUT/DELETE /api/v1/projects/{pid}/workflows/{wid}/schedules` + `pause/resume/run-now` 动作；SKIP LOCKED 轮询 tick（lifespan 循环 `GIS_WORKFLOW_SCHEDULE_TICK_S` + Celery `workflow_schedule_tick` 任务）；misfire：skip 丢弃错过 / run_once 补跑一次。
- Webhook 触发：`POST /api/v1/hooks/workflows/{token}`（免登录，HMAC-SHA256 摘要密钥 + ±300s 时间窗 + delivery id 防重放）+ 钩子管理面 `…/workflows/{wid}/hooks`（明文凭证一次性返回）。
- 运行指标：`GET …/workflows/{wid}/metrics`（run_count/成功率/p50/p95/复用命中率/失败原因，窗口 1..365 天）；前端「调度 / 指标」标签（SVG 条形零依赖）。
- 治理：模板行经 POST run / 调度 / webhook 触发一律 409 `template_requires_instantiation`（含实例化端点提示）；对比 peer 列表支持 `q` 搜索与分页续载。
```

## 后续（不在本波，ADR-0331 Consequences 已记）

调度触发 durable job 化；webhook secret 轮换端点（当前轮换=删钩子重建）；调度执行历史台账（当前仅 last_run_id 指针）。

## 独立 review（本 PR 前置，已收口）

subagent 对抗 review：1 P0 / 2 P1 / 15 P2 → **P0/P1 全部修复**（工厂依赖形状 500、防重放绑定已签名材料 `(hook_id, sig_sha256)` 复合唯一 + 缺省 id 签名派生、流式 body 限额），P2 修复 9 项 / 披露缓记 6 项。逐条处置与复验证据见 `planning/GOAL-20261206-P4-WORKFLOW-SCHEDULES-WEBHOOKS-METRICS/REVIEW.md`。

## 测试计划（合并前）

- [ ] CI 后端 gate（pytest + ruff + 迁移）
- [ ] CI 前端 gate（typecheck + lint + test:ci + build）
- [ ] db-migrations lane（真实 PostGIS 上 0115）
