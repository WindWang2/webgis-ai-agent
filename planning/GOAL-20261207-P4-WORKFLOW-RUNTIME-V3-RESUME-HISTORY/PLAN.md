# PLAN — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

九个工作包顺序实现；每轮单一改动 + 亲自验证 + LEDGER 记账。

## 后端

### WP1 调度触发 durable job 化
- 新模块 `app/services/workflow_runtime/schedule_jobs.py`：
  - `slot_idempotency_key(schedule_id, slot)` → `"wf-schedule:{schedule_id}:{slot}"`（slot = 被认领的到期时刻 ISO；analysis_tasks.idempotency_key 唯一约束即幂等锁）。
  - `dispatch_schedule_fire(claim, *, factory=None)`：`DurableJobStore.create_sync`（task_type=`workflow_schedule_fire`、kind=workflow、idempotency_key=slot 键、max_retries=3）→ pending→queued 原子认领 → Celery `apply_async` → 回填 celery_task_id。幂等命中 / 并发认领失败 → 返回 reused（不重复入队）。
- `schedule_tasks.py` 加 worker 任务 `workflow_schedule_fire(job_id, schedule_id, slot, workflow_id, project_id, inputs_json)`：`durable_job()` 上下文（认领/心跳/终态/重复投递守卫）内 `WorkflowEngine.execute_workflow_run`（与 `_default_trigger` 同线程纪律）→ 台账行 status=triggered + run_id 回填 + `schedule.last_run_id/last_run_at` 回填；异常 → 台账 failed + error_code。
- `schedules.py` `tick`：认领事务内为 will_run 行插入台账行（status=pending，唯一 `(schedule_id, slot)` 约束）；触发阶段二选一——`trigger` 注入（既有同步路径，测试/兼容）或默认 durable dispatch（生产）。dispatch 失败 → 台账 failed/DISPATCH_FAILED。`run_now` 保持同步触发 + 台账行（slot=now ISO，绕过 slot 节拍语义）。

### WP2 Webhook 密钥轮换
- `workflow_webhook_hooks` += `grace_secret_sha256`、`grace_until`（迁移）。
- `webhooks.py`：`rotate_hook(db, row, grace_seconds=600)` → 旧摘要进 grace 字段、新摘要覆盖、一次性明文返回、deliveries 记 `rotated` 行（sig_sha256=sha256("rotate:"+新摘要) 满足唯一约束）；`verify_signature_with_grace(hook, header, body, now)`：当前摘要失败且 grace 有效 → 尝试 grace 摘要（命中即接受）；宽限后拒绝。
- 路由 `workflow_hooks.py`：`POST …/hooks/{hook_id}/rotate` → `HookRotateResponse`（hook + 一次性 secret + grace_until）。

### WP3 调度执行历史台账
- 新表 `workflow_schedule_runs`（id 自增、schedule_id FK CASCADE、slot String(64)、run_id、status ∈ {pending,triggered,failed,skipped}、triggered_at、error_code、created_at；唯一 `(schedule_id, slot)`；索引 schedule_id+triggered_at 倒序）。
- 端点 `GET …/schedules/{schedule_id}/runs?limit=&offset=`（`ScheduleRunListResponse`，limit≤100 默认 20，triggered_at 倒序）。
- 前端 SchedulePanel 加「历史」子标签（分页列表 + 状态徽标 + error_code）。

### WP4 失败节点续跑
- 迁移：`workflow_runs` += `parent_run_id`、`resume_from_node`（nullable String，无 FK，同 durable_job_id 惯例）。
- 引擎最小增量（additive，缺省零行为变化）：`_execute` 加 `parent_run_id`/`resume_from_node` 参数落到 run 行；`resume_run` 传 `parent_run_id=prior.id`；`rerun_from_step` 泛化为 `rerun_steps(from_steps: 集合, arg_overrides: 可选)`（原 `rerun_from_step` 变单步委托），并传 `parent_run_id=prior.id`、`resume_from_node`。
- 新服务 `app/services/workflow_runtime/run_recovery.py`（本目标所有权域新文件）：typed `RunRecoveryError`；`resume_from_node` 编排（failed 守卫、from_node 存在性、DAG 无环、幂等：存在同 parent+from_node 的非 failed 子 run → 直接返回该子 run）。
- 路由：`project.py` resume 端点加 `from_node` 分支（调 run_recovery 校验 + 引擎 rerun 路径）；typed 422 = NODE_NOT_FOUND / CYCLE_DETECTED；非 failed run → 409（与既有 resume 冲突语义一致）。

### WP5 对比差异重跑
- 新端点 `POST /projects/{p}/runs/{run_id}/rerun-diff {peer_run_id, step_ids}`（新路由文件 `workflow_run_recovery_routes`→ 挂 tag `workflow-runtime`）。
- `run_recovery.rerun_diff`：同 project + 同 workflow 守卫（否则 typed 422 WORKFLOW_MISMATCH）；`diff_runs(run, peer)` 取选中 step_changes（未知 step → 422 STEP_NOT_IN_DIFF）；peer 参数从 peer 的 manifest args 提取（缺失 → 422 PEER_PARAMS_UNAVAILABLE）；受影响集 = 选中步 ∪ descendants；引擎 `rerun_steps` 执行（上游按种子复用 = WP4 同机制），`parent_run_id=run.id`。

### WP6 指标时间序列
- `metrics.py` `workflow_run_metrics_series(db, workflow_id, window_days, bucket∈{hour,day}, now)` → series[]（bucket_start/run_count/success_rate/p50_ms/p95_ms/reuse_hit_rate；口径与窗口聚合一致，分桶内诚实降级）。
- 响应模型 additive：`WorkflowRunMetricsResponse` += `bucket`、`series[]`；端点加 `bucket: str = "day"` 参数（非法 → 422）。
- 前端 metrics.ts：`seriesPath` 纯函数（SVG polyline points）；MetricsPanel 加 run_count 折线（`role="img"` + 文字摘要）。

## 前端

### WP7 模板实例化校验面板
- `lib/workflow/templates.ts`：`validateTemplateParams(schema, values)` 纯函数（必填 / string|number|boolean|enum / 枚举成员）→ 字段级错误 map。
- `TemplateGallery.tsx`：实例化前渲染参数表单（按 inputs_schema），校验失败不发请求 + 字段级错误显示；i18n `workflowEditor.*` 扩键（zh/en 同键集）。

### WP8 j68 旅程
- `frontend/e2e/journeys/j68-workflow-resume-history.journey.ts`（mock 档有状态路由：创建调度 → run-now → 历史出现 → resume 失败 run → 指标折线出现）；registry.ts 末尾 1 行。

## 文档
- ADR-0334（`docs/adr/0334-workflow-runtime-v3-resume-history.md`，Status: 已实现）；CONTEXT.md「Workflow & WorkflowRun」补续跑/历史/轮换；UBIQUITOUS_LANGUAGE.md 补 4 词条。

## 验证顺序
pytest 新增子集 → alembic upgrade head + wiring 测试 → 契约快照重生成（API_SNAPSHOT_UPDATE/API_CONTRACT_FIELDS_UPDATE + scope matrix + api docs）→ vitest → Playwright j68 → lint/typecheck → test:ci ×2 → build ×1 → review → rebase → PR。
