# BASELINE — P4 工作流调度与触发（2026-12-06，origin/master `c8b93d7b4` 实测）

## 运行时现状（逐文件核实）

- `app/services/workflow_runtime/` 含 29 个模块：`driver.py`（1556 行，**V5 instance 执行器**——驱动的是 `workflow_runtime` 实例，不是 `WorkflowRun`）、`store.py`（1024）、`service.py`（1089）、`compare.py`（330，ADR-0324 纯函数 diff）、`templates.py`（247，ADR-0324 模板库）、`metrics.py`（**仅 11 行——是 Prometheus dispatch gauge（`workflow_dispatch_slots_*`），不是运行指标**；任务书「已有运行指标采集」与实测不符：run_count/success_rate/p50/p95 需从 `workflow_runs` 表现算，本目标新建采集）。
- **两套执行体系辨析**（关键事实）：
  1. V5 instance 体系：`POST /workflow-runtime/instances/{id}/run` → `WorkflowRuntimeService.run_instance` → `driver.py`（`Driver.run`，:131）。
  2. 项目工作流体系：`POST /projects/{project_id}/workflows/{workflow_id}/run`（`project.py:401`）→ `WorkflowEngine.execute_workflow_run`（`workflow_engine.py:945`，async，创建并**同步执行** `WorkflowRun`，run 行在 `_execute` 内创建 :518）→ offload 范式 `_run_workflow_engine`（`project.py:55`）。
  - 本目标的「创建 WorkflowRun」属体系 2；「复用既有 driver」落实为复用 `WorkflowEngine.execute_workflow_run`（唯一 run 创建+执行入口，`resume_run`/`replay_run` 均要求既有 run），不建第二执行器。
- **模板行标识**：`workflows.created_from_session == "workflow-template"` 哨兵（`templates.py:37`，`is_template()` :53）；POST run 路由目前**不拦**模板行（评审残余，`planning/.../PR_BODY.md:42`）。
- **对比 peer 现状**：`GET /projects/{project_id}/runs`（`project.py:443`）已支持 `limit/offset/workflow_id`（默认页 20 由 `clamp_pagination` 决定），**无 `q` 搜索、无状态过滤**；前端 `use-workflow-workspace.ts` 的 `runs` 只装首页，`ComparePanel`/`RunCompareView` 从已加载页选 peer（评审残余 :48「限于首页 20 条」）。
- **无调度/Webhook**：`git grep -i "schedule|cron|webhook"` 在 workflow_runtime 面只命中重试事件常量与 `hooks.py`（**内部补偿 hooks，非 webhook**，命名需避开）；无 Celery beat（`beat_schedule` 0 命中；`task_queue.py` 221 行，`task_always_eager=not USE_REDIS`，include 列表注册任务模块）。
- **有界 webhook 先例**：`app/api/bounded_webhook.py`（8 KiB 限额，仅对 path 以 `/webhook` 结尾的路由生效）；免鉴权 POST 先例 `POST /spatial-events/webhook`（scope `mission:write`，auth_user=N）。
- **模型**：`app/models/project.py` — `Workflow`（:82，`created_from_session` 哨兵字段）、`WorkflowRun`（:150，status CheckConstraint ∈ pending/running/completed/failed/cancelled，`started_at`/`completed_at`/`error_message`/`input_bindings`/`project_id` 冗余列）。
- **迁移**：唯一 head `0114_workflow_package_project_scope`（静态解析 + 多行 tuple down_revision 处理验证）；新迁移直接链其下。`Base.metadata.create_all` 供测试库（新 ORM 模型自动进测试 schema）。
- **契约设施**：`docs/dev/endpoint-scope-matrix.csv`（914 行，`method,path,scope,auth_admin,auth_user`）；`scripts/generate_endpoint_scope_matrix.py` 自动枚举路由（scope 规则表 `DOMAIN_RULES`，workflow 域现有 `workflow-runtime: (workflow:read, workflow:write)`）；response_model 覆盖测试 `tests/unit/api_contract/test_response_model_coverage.py`；OpenAPI 字节快照 `tests/quality/test_api_compatibility.py`（`API_SNAPSHOT_UPDATE=1`）。
- **REST 守卫范式**：`ProjectService.get_project_with_auth`（读）/`get_project_for_write`（写）→ 失败 404 不泄漏存在性；typed 冲突范式 `workflow_compare.py:82`（422 + `{"code": ..., "reason": ...}`）。
- **前端**：面板组 `components/sidebar/workflow/`（compare-panel/run-inspector/lineage-list/recovery-actions/runtime-inspector，容器 `components/sidebar/project-tab.tsx` + `lib/hooks/use-workflow-workspace.ts`）；API 边界 `lib/api/project.ts`（`fetchWorkflowRuns` :318，Page 形）；i18n `messages/<locale>/workflowEditor.json` 已存在，注册点 5 处（zh/en import、AppMessages 类型、zh/en catalog）；e2e registry `e2e/helpers/registry.ts`（末条 j63，行尾追加范式）。
- **Python 依赖**：sqlalchemy 2.0.57 / fastapi 0.162.0 / pydantic 2.14.2 / pytz 2026.6 / tzdata 2026.6 在 lock；**无 croniter**——cron 解析按任务书用标准库自实现（分钟/小时/日/月/周五字段受限子集）。

## 环境

- worktree：`../wt-20261206-p4`，分支 `zcode/p4-workflow-schedules-webhooks-metrics-20261206-c8b93d7b`。
- open PR：#2365（P1 CI 门禁——触及 `project.py`、派生快照）、#2366（P3 图集 v2——触及 `registry.ts`）。重叠记录见 DEDUP_MATRIX。
- 内存 64 GB（可用 ~48 GB）；并行度 ≤2。

## 与任务书的三处事实修正

1. `metrics.py` 现状 = dispatch gauge（11 行），运行指标为**新建**采集（本目标 WP4 从 `workflow_runs` 现算，`metrics.py` 追加纯函数，不动既有 gauge）。
2. 「复用既有 driver」= 复用 `WorkflowEngine.execute_workflow_run`（项目工作流执行入口）；`workflow_runtime/driver.py` 驱动 V5 instance，与 WorkflowRun 不同体系，不接入。
3. Webhook 触发为同步执行（与既有 POST run 同款 offload），202 + run_id 在 run 创建完成后返回——「异步 202 立即返回」需要拆 engine 的创建/执行熔点，属改执行语义，被边界禁止。
