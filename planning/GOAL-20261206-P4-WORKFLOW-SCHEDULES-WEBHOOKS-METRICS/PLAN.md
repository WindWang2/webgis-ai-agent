# PLAN — P4 工作流调度与触发（ADR-0331）

基线 `c8b93d7b4`；worktree `../wt-20261206-p4`。单头 `0114_workflow_package_project_scope` 之下加一个迁移（三表合一，保 heads=1）。

## WP1 定时调度器（后端）
1. 模型（`app/models/project.py` 追加 + `__all__`）：`WorkflowSchedule`（表 `workflow_schedules`）：id、project_id（冗余，与 WorkflowRun 同款反范式）、workflow_id（FK CASCADE）、kind ∈ {cron, interval}（CHECK `ck_workflow_schedule_kind`）、expr（interval 为秒数正整数字符串；cron 为 5 字段表达式）、timezone（IANA 名）、misfire ∈ {skip, run_once}（CHECK `ck_workflow_schedule_misfire`）、inputs_json、enabled、next_run_at、last_run_at、last_run_id、created_by、created_at；索引 `idx_workflow_schedule_due (enabled, next_run_at)`、`idx_workflow_schedule_workflow`。模型 Index 名与迁移一字不差（0032 教训）。
2. 迁移 `0115_workflow_schedules_hooks_deliveries`（`down_revision="0114_workflow_package_project_scope"`，0110 幂等模板 `_table_exists()`）：一次建三表（schedules、webhook_hooks、webhook_deliveries）。
3. `app/services/workflow_runtime/schedules.py`：
   - `parse_schedule(kind, expr, tz) -> ScheduleSpec`（typed 校验）；cron 解析为标准库自实现 5 字段子集（`*`、`*/n`、`a-b`、`a-b/n`、列表；DOM/DOW 均受限时取 OR——Vixie 语义），**不新增依赖**（DECISIONS D3）。
   - `compute_next_run(prev, tz, kind, expr)`：cron 用字段集约束的候选推进算法；interval 为 `prev + n*interval`；全部 naive UTC 存库（store.py :75 同款），tz 只影响 cron 的本地化推进。
   - misfire 语义：tick 时 `next_run_at <= now` 为到期；`skip`——`next_run_at` 直接快进到第一个 ≥ now 的未来时刻（错过次数丢弃）；`run_once`——只补跑一次（触发一次后快进到未来）。
   - `tick(now=None, factory=SessionLocal, limit=64)`：单事务 `SELECT … WHERE enabled AND next_run_at <= :now ORDER BY next_run_at LIMIT :n` + `.with_for_update(skip_locked=True)`（PG 行锁；SQLite 方言自动忽略，docstring 注明）→ 对每行：misfire 快进、创建 run（见 4）、更新 `next_run_at/last_run_at/last_run_id`、commit。同一到期行被两个并发事务拿到的第二者在 SKIP LOCKED 下看不到该行（PG）；SQLite 测试路径靠「先提交者推进 next_run_at」保证只触发一次。
   - `pause/resume/run_now`：pause → enabled=False；resume → enabled=True + `next_run_at=recompute(now)`（暂停期间不再累计到期，避免恢复时风暴）；run_now → 立即触发一次且不影响 `next_run_at`。
4. 执行链：`_trigger_schedule(db_row)` → `asyncio.to_thread(_worker)` 内 `SessionLocal()` + `WorkflowEngine.execute_workflow_run(thread_db, workflow_id, get_tool_registry(), input_bindings=row.inputs_json, expected_project_id=row.project_id, session_id=None)`（与 `project.py:401` POST run 同款；「复用既有 driver」= 此入口，V5 driver.py 属 instance 体系不接入）。tick 本身同步（store 风格），run 创建 offload 线程。
   - Celery 包装：`@celery_app.task(name="app.services.workflow_runtime.schedules.workflow_schedule_tick")`（include 注册进 `task_queue.py` include 列表）。
   - lifespan 循环：`_periodic_workflow_schedule_tick`（照 `main.py:749-769` `_periodic_workflow_recovery_sweep` 范式；env 间隔、0=关；shutdown cancel 照 `main.py:564-569`）。**不建第二调度器**：全仓只有这一条 tick 通路。
5. REST `app/api/routes/workflow_schedules.py`（prefix `/projects/{project_id}/workflows`，tags=["Workflow Schedules"]；schema 在 `app/schemas/workflow_schedule_schema.py`；response_model 全配）：POST/GET `/…/schedules`、PUT/DELETE `/…/schedules/{schedule_id}`、POST `/…/schedules/{schedule_id}/{pause,resume,run-now}`。守卫：`get_project_with_auth`（读）/`get_project_for_write`（写）→ 404 不泄漏；workflow 归属校验同款。

## WP2 Webhook 触发（后端）
1. 模型：`WorkflowWebhookHook`（id、project_id、workflow_id FK、token_sha256(64, unique idx)、secret_sha256(64)、algo 固定 "hmac-sha256"、enabled、created_by、created_at）、`WorkflowWebhookDelivery`（delivery_id unique、hook_id FK、received_at、status、run_id、detail）。唯一约束 `uq_workflow_webhook_delivery_id`。
2. `app/services/workflow_runtime/webhooks.py`：
   - `verify_signature(header, body, secret, ts)`：`X-Webhook-Signature: t=<epoch>,v1=<hex>`；HMAC-SHA256 over `f"{ts}.{body}"`；时间戳窗口 ±300s（compare_digest 全程）。
   - `is_replay(db, delivery_id)`：insert-first + IntegrityError 捕获 = 重放（唯一约束即锁，无 TOCTOU）。
   - `create_hook(db, …)` → 一次性返回明文 token + secret（库中只存 sha256 摘要）。
3. 路由 `app/api/routes/workflow_hooks.py`：`POST /hooks/workflows/{token}`（免登录；body 手工限额 ≤8KiB 后读原始字节，HMAC 验签须原始字节）；校验顺序 token(404 不泄漏) → 签名(401) → 时间戳(403) → 重放(409) → enabled(403) → workflow/模板(404/409)；成功 `execute_workflow_run` offload → 202 + run_id。schema：typed 错误 `{"code": …}`。
   - 管理面：`POST/GET/DELETE /projects/{project_id}/workflows/{workflow_id}/hooks`（写守卫，创建一次性返回明文）。

## WP3 治理与对比分页（后端）
1. `project.py` POST run（:401）：`is_template(workflow)` → 409 `{"code": "template_requires_instantiation", "instantiate_endpoint": "/api/v1/projects/{project_id}/workflow-templates/{template_id}/instantiate", …}`（templates.py 哨兵复用；import 放函数内防循环）。
2. `ProjectService.list_workflow_runs` + `GET /projects/{project_id}/runs`：加 `q`（workflow 名称 / run id 前缀模糊，参数化 LIKE，转义 %/_）与 `status` 过滤（词表校验 422）；对比端点本就接受任意两 run id，不动。

## WP4 指标（后端+前端）
1. `app/services/workflow_runtime/metrics.py` 追加（不动既有 gauge）：`workflow_run_metrics(db, workflow_id, window_days=30)` 纯 SQL 聚合：run_count、success_rate（completed/(completed+failed)，分母 0 → None）、p50/p95 ms（`completed_at-started_at` Python 侧百分位，样本按 created_at 排序线性插值）、reuse_hit_rate（`run_manifest.reuse` 证据可得时，否则 None——诚实降级）、failure_reasons[]（error_message 归一化 top 5 + count）、window_days。
2. 路由：`GET /projects/{project_id}/workflows/{workflow_id}/metrics`（workflow_schedules.py 同文件或独立——**独立文件 `workflow_metrics.py` 不建，放 workflow_schedules.py 内**以收敛注册面；response_model 全配）。
3. 前端：`lib/workflow/schedules.ts`（API + cron 前端校验纯函数 + 类型）、`lib/workflow/metrics.ts`（API + 类型 + 摘要纯函数）；`components/workflow/schedule/SchedulePanel.tsx`（列表/新建/编辑/暂停/恢复/立即运行/下次运行；cron 即时校验文案）；`components/workflow/metrics/MetricsPanel.tsx`（原生 SVG 条形：耗时分布/失败原因/复用命中率；`role="img"` + 文字摘要）；入口：`components/sidebar/workflow/` 新 `schedule-metrics-tabs.tsx` 挂进 project-tab 工作流详情（与既有 runs 列表并列的标签页）。i18n：新命名空间 `workflowSchedule`（zh-CN/en-US 同键集）+ `workflowEditor.json` 扩键；`messages.ts` 最小注册（import×2 + 类型×1 + catalog×2）。

## WP5 旅程与文档
1. vitest：`components/workflow/schedule/SchedulePanel.test.tsx` + `components/workflow/metrics/MetricsPanel.test.tsx` + `lib/workflow/schedules.test.ts` ≥10 用例（创建调度、校验错误、暂停/恢复、立即运行、下次运行时间、指标渲染、失败原因摘要、模板行 409 提示、对比分页切换、键盘操作）。
2. Playwright `e2e/journeys/j64-workflow-schedule.journey.ts`（mock 档：创建调度 → 立即运行 → 指标更新）；`registry.ts` 末尾追加 1 行。
3. 文档：`docs/adr/0331-workflow-schedules-webhooks-metrics.md`（Status: 已实现）；CONTEXT.md Workflow 条目补「调度 / Webhook / 指标」；`UBIQUITOUS_LANGUAGE.md` 补「调度 / Webhook 钩子」。

## 测试矩阵（oracle 分解）
- `tests/unit/workflow_runtime/test_p4_schedules.py` ≥10：cron 解析各形态、interval 解析、时区推进、misfire skip、misfire run_once、SKIP LOCKED 两事务只触发一次、暂停不触发、run_now、next_run_at 单调、resume 重算。
- `tests/unit/workflow_runtime/test_p4_webhooks.py` ≥8：正确签名 202、错签 401、过期 403、重放 409、禁用 403、token 不存在 404、非本人 hook 管理隔离、明文只返回一次/摘要落库。
- `tests/unit/workflow_runtime/test_p4_metrics.py` ≥4：聚合正确、空窗诚实降级、p50/p95、失败原因分布。
- 治理 ≥3：模板行 POST run 409 + 实例化提示、普通行不受影响、错误码契约。分页 ≥3：q 搜索、status 过滤、offset 分页。
