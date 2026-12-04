# DECISIONS — GOAL-20261130-05-BATCH-GIS-PRODUCTION

> 主 Agent 亲读代码后定稿（2026-12-01）。每条含依据 path:line。

## D-1 批次父对象 = 单 durable job（新 JobKind `batch_production`），沿用 atlas/series 惯用法

- 依据：`jobs/lifecycle.py:46-74` 注释明确 "DB 列 String(20) 无 CHECK —— 新 kind 纯加性"；`atlas_batch/tasks.py:23-41` 与 `series_production` 的"durable_job 薄壳 + executor 成员循环"是仓库权威父层惯用法。
- 不新建状态机/任务表：父进度/取消/重试/心跳/幂等/恢复全部继承 `analysis_tasks` + `DurableJobStore`（store.py:137+）。
- Celery 任务 `app.services.batch_production.tasks.run_batch_production`，注册进 `task_queue.py` include。

## D-2 子实例 = 既有 `ModelAuthoringService.instantiate_model + run_model_instance`；每 child 独立合成 session 命名空间

- 依据：supersede 不变式 `workflow_runtime/service.py:194-202`（同 session+package 活跃实例被 SUPERSEDED）；`bindings.py:113-119` ref 必须本会话可读；任务书红线"不把子任务绑到用户 live 会话"。
- child session id：`bpx-{job_id}-{child_index:03d}-{attempt}`（列 String(255) 足够；唯一 per attempt）→ 天然规避 supersede、零污染用户会话、产物 ref 天然隔离。
- 输入 ref：child 启动时从 `source_session_id` 经 `session_data_manager.get/store` 诚实复制（≤16/child = MAX_BINDINGS_PER_CALL），映射 source_ref→child_ref 记入 receipt；复用指纹按内容（`fingerprints.py:135 input_content_identity`）跨 child 仍命中。
- 不用 parent_instance_id 指针伪装父子（那是 subworkflow 树语义 + ≤32 活跃上限 store.py:213-225）；父子关系走 D-4 新列。

## D-3 扇出 = 单 durable job 进程内有界 asyncio 并发（信号量），不开 n×worker

- 依据：driver 本就 asyncio 进程内（driver.py:84-127）；`dispatch_slots` 每事件循环信号量先例（dispatch.py:50-82）；任务书"避免开 n×workflow workers"。
- `max_concurrency` ∈ [1,8]（请求声明，默认 2），heavy 节点仍走既有 dispatcher（local/durable/auto）。

## D-4 父子关系 = workflow_instances 加性列 `batch_job_id` + `batch_child_key`（迁移 0111），父状态纯派生

- 依据：`analysis_tasks` 无 parent 列（db_model.py:111-186 实查）；subworkflow 指针列语义不同不可挪用；加性可空列 + 索引是 `g46_linked_exploration_views.py:33-37` 既有 re-entrant 惯用法。
- 子实例权威仍在 `workflow_instances`（状态/CAS/journal 不动）；父 result_summary 只落**有界 child receipts 投影**（JobView 新 additive `child_status ≤100`，同 page_status/member_status 惯用法 views.py:96/139）。
- query 面：InstanceStore 新方法 `list_batch_instances(owner_scope, batch_job_id, limit)`（只读，appenditive）。

## D-5 合同与幂等

- `app/schemas/batch_production_schema.py`：`BatchRunRequest{model_slug, project_id, version?（pin 发布版）, source_session_id, children[]|axes[]+expand_mode(cartesian|zip), failure_policy(continue_independent|stop_on_fatal), max_concurrency, deadline_per_child_s≤300, summary_fields[{node_id,field,unit}≤4], region_disjoint:bool}`。
- 上限：children ≤100（env `BATCH_PRODUCTION_MAX_CHILDREN`，硬顶 200，typed `TOO_MANY_CHILDREN`）；axes ≤4 × values ≤100；参数校验复用 `validate_param_values`（service.py:50）。
- plan fingerprint = sha256(canonical{package_id,version,package_fingerprint,normalized children,failure_policy,caps,summary_fields})；提交幂等 key = `build_execution_key("batch_production", source_session, {plan_fingerprint}, owner, org)`（submit.py:33-58）→ 重复提交回同一 job（`analysis_task_reused`）。

## D-6 plan 预览零写

- 只读校验：发布存在性（registry.resolve require_published）、逐 child 参数合法、axes 组合数**先算后展开**、refs 在 source session 可读、#2286 覆盖态标注（不跑供给）、预算估计（实例数/并发/deadline）。不创建实例/文件/MapSpec。

## D-7 汇总投影诚实语义

- 行 = child receipt 派生：status/param echo/output refs/error/reuse 计数；按 (轴标签, child_key) 稳定排序。
- 度量提取仅在 `summary_fields` 显式声明时：读 child 输出 payload（有界读取），未声明/单位不一致/失败/跳过 → 不填 0、不计入成功分母，`not_comparable` typed 原因；重叠区域总和仅在 `region_disjoint=true` 且模型指纹一致时允许。
- 汇总产物 = source_session 内一个 summary ref（有界表）+ API 有界预览；大载荷走 ref/分页。

## D-8 取消/失败/恢复

- 父取消 = `/tasks/jobs DELETE` 既有两阶段（routes/jobs.py:169）→ watchdog → executor 停止排新 child + `cancel_instance` 在跑 child（service.py:294）→ 等真实终态 → confirm_cancelled；已完成 child receipt 保留。
- 失败策略：`stop_on_fatal`（fatal=typed 权限/数据缺口类）停排新 child，-running 自然收尾，父 partial 如实；`continue_independent` 默认。
- 恢复：job retry（start_retry）→ executor reconcile：最新 attempt terminal-succeeded 的 child 跳过，failed/cancelled/缺失的 child 新 attempt（新 child session id）；FAILED 实例必须走 `retry_failed_nodes` 门（service.py:242）；late success 不可覆盖 cancelled（lifecycle IMMUTABLE）。
- child 级重试：`POST /batch-runs/{job_id}/children/{child_key}/retry` 仅对该 child 开新 attempt。

## D-9 面向双入口

- REST `/api/v1/batch-runs`：`POST /plan`（零写）、`POST /submit`（202）、`GET /{job_id}`（父+子分页+汇总预览）、`GET /{job_id}/children`、`POST /{job_id}/cancel`、`POST /{job_id}/children/{child_key}/retry`。owner 三元组鉴权（atlas_jobs.py:110-129 模式），非 owner 404。
- Pi 工具 `app/tools/batch_production_tools.py`：plan/submit/status/cancel/retry_child/results（bounded digest；tier=2）。注册 append-only（`app/tools/__init__.py` `_TOOL_MODULES`）。

## D-10 前端最小接线

- Model Builder 工具栏"批量运行"入口（model-builder-tab.tsx:732 旁）→ `frontend/components/batch/` 面板（选择已发布模型/轴/参数表导入 CSV 受控解析/预览/提交/监控/取消/重试/逐 child 打开）。
- tasks-tab `KIND_LABEL_KEYS` 增 `batch_production` + child 展开行；`frontend/lib/api/batch-runs.ts`；i18n ns `batchRuns` 双语注册。
- 轮询用 `use-job-center.ts`/`useBoundedPoll` 既有纪律；不新建 websocket。

## D-11 明确不做

- 不做 what-if 采纳、atlas、export batch、工程包、文件中心、第二 scheduler/registry；不自动合并 child 地图（child 产物仅在用户显式选择时经既有 MapSpec apply）；无自动"采纳最优 child"。

## 预算/性能预算（WP6 实测目标）

- plan 展开 ≤100 child p95 < 300ms（纯内存+少量 DB 读）；submit 原子路径 < 200ms；child 吞吐受 max_concurrency 与 governor 预算；cancel latency = watchdog 周期(2.5s)+child 终态收敛；RSS 有界（child payload 复制 ≤16 refs）。
