# BASELINE — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

- 基线：`origin/master` `4a73b6787`（2026-12-07），与任务书一致，无需重核。
- worktree：`/home/kevin/projects/webgis/wt-20261207-p4`，分支 `zcode/p4-workflow-runtime-v3-resume-history-20261207-4a73b678`。
- Python：复用主仓 venv `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（3.12.15，deps 对 worktree import OK）。
- 前端：worktree 内 `pnpm install --frozen-lockfile` 成功。

## 开局三读结论（2026-12-08 实测）

### a. master 状态
`origin/master --first-parent -20`：HEAD = `4a73b6787`（#2378 pnpm-lock overrides hotfix）。前置波次 #2368（P4 调度 v1）、#2367（P5）、#2366（P3 atlas）、#2365（P1）均已合入。

### b. open PR
唯一 open：**#2379**（p1: CI 门禁与派生文件清零）。它对本目标 4 个所有权文件的改动全部为**注解/收窄**（无行为变化），rebase 时保留双方即可：
- `app/api/routes/workflow_hooks.py`：`TYPE_CHECKING` import + 4 个返回类型注解（`WebhookTriggerResponse` / `Select[Workflow]` / `HookCreateResponse` / `HookListResponse` / `HookActionResponse`）
- `app/api/routes/workflow_schedules.py`：`TYPE_CHECKING` import + `_require_schedule` 返回 `tuple[Workflow, str, str]` + 8 个端点返回注解
- `app/services/workflow_runtime/schedules.py`：`ScheduleError.__init__` 返回注解 + tick 回填处 `except Exception` → `except SQLAlchemyError` + debug 日志
- `app/services/workflow_runtime/webhooks.py`：`WebhookError.__init__` 返回注解

### c. 关键代码事实（供实现引用）
- **调度 v1**：`schedules.py` `tick(now, factory, trigger, limit)` 两阶段（SKIP LOCKED 认领 → 锁外同步 `_default_trigger`）；`slot` 概念不存在（本波以「被认领的到期时刻」为 slot）；`run_now` 同步不动节拍。
- **durable job**：表 `analysis_tasks`（`idempotency_key` String(128) unique）；`DurableJobStore.create_sync/dispatch via submit_durable_job`；`durable_job(job_id, session_factory=)` worker 上下文（重复投递 AlreadyFinished / 认领 CAS / 心跳 / 终态）；崩溃恢复 = lifespan `_periodic_stale_job_sweep`（60s sweep_stale/sweep_orphans）；`start_retry` 上限 `max_retries`。测试模式：eager（tests/conftest.py 钉 `USE_REDIS=false`）+ stub apply_async（tests/jobs/test_job_celery_e2e.py）。
- **run 引擎面**：唯一入口 `WorkflowEngine.execute_workflow_run`（workflow_engine.py:945）；`_execute` 建 `WorkflowRun` 行（:518）；已有 `resume_run`(:1089)（failed/cancelled + completed_steps 种子重建 + 输入指纹漂移拒绝）、`rerun_from_step`(:1452)（from_step+descendants 失效、其余种子复用、capability re-resolution 失效、输入漂移拒绝）、`validate_dag`（拓扑排序）。**`WorkflowRun` 无 `parent_run_id` 列**（本波迁移新增）。
- **RunCompare**：`compare.diff_runs(a,b)` → `RunDiff.step_changes[]`（step_id 定位；params 来自 manifest args 兜底 graph args_template）。
- **指标**：`metrics.workflow_run_metrics`（窗口聚合 + reuse 代理 = run_fingerprint 重复率）；端点 `GET …/workflows/{w}/metrics`。
- **routes**：run 面 `/projects/{p}/runs/{run_id}/{replay,resume,rerun}` 在 `project.py`（非本波所有权清单，但也不在禁区；resume 需要 from_node 分支 → 最小改动，见 DEDUP_MATRIX）；schedules/metrics/hooks 面在本目标所有权文件内。scope 矩阵按 router tag 映射（`workflow-runtime` / `hooks` 已有），新端点复用既有 tag 即自动覆盖。
- **前端**：`SchedulePanel.tsx`（464 行）、`MetricsPanel.tsx`（原生 SVG 条形）、`lib/workflow/{schedules,metrics,templates}.ts`、i18n `workflowSchedule.json`/`workflowEditor.json`（zh/en 各 71/81 行）；journey j64 = mock 档有状态路由范式；registry.ts 43 个 journey、末尾 j65。
- **迁移风格**：0115 = 纯 `op.create_table` + `_table_exists` 幂等守卫 + down_revision 链（heads 恰 1）。
