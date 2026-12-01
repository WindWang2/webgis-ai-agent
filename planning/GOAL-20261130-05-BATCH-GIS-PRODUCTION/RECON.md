# RECON — GOAL-20261130-05-BATCH-GIS-PRODUCTION

> 三个只读侦察 agent 产出（runtime/jobs、模型执行链、批次面/前端/约定），本文件为主 Agent 复核后的关键事实摘要。全部为 BASE `316d8d1590` 实测 path:line。

## A. 执行基底（workflow_runtime + jobs）

- `app/services/workflow_runtime/driver.py:84-127` `Driver`：纯 asyncio 进程内执行；`max_concurrency` 硬顶 4（driver.py:108）；`run()` 默认 deadline 60s、model 路径 clamp ≤300s（model_authoring/service.py:499）。
- **无 Celery 包装 workflow run**：`WorkflowRuntimeService.run_instance` 仅被 REST `app/api/routes/workflow_runtime.py:238` 与 `model_authoring/service.py:497` 调用 → 长批次不能塞进单个 Driver.run 请求内执行。
- `app/services/workflow_runtime/store.py:163` `InstanceStore`：workflow_instances/nodes/events 全 DB 化；节点 CAS `transition_node(state_revision)`（store.py:318-402）、run lease（store.py:563-614）、orphan 两级 lease 恢复（store.py:637-684）、周期 sweep `recovery.sweep_recoverable`（recovery.py:57，app lifespan 60s）。
- 子工作流指针列已存在：`workflow_instances.parent_instance_id/parent_node_id`（db_model.py:842-843）；`SubworkflowExecutor` 深度≤3、每 owner 活跃子≤32（subworkflow.py:30-32）、父取消传播、deadline 继承；debug children 聚合查询已存在（routes/workflow_runtime.py:452-459）。
- supersede 不变式：同 `session_id`+`package_id` 活跃实例被置 SUPERSEDED（workflow_runtime/service.py:194-202）；`parent_instance_id` 非空则跳过（194 行条件）。
- CANCELLED 吸收态：workflow contracts.py:85 与 jobs lifecycle.py:135-136；取消后恢复只能新 attempt（jobs）或 clone（workflow terminal→clone_run service.py:353）。
- FAILED 实例拒绝 run_instance，必须先 `retry_failed_nodes`（service.py:242）。
- Durable jobs：`analysis_tasks` 表（db_model.py:111-186，status CHECK 8 值，**无 parent_job_id/group 列**）；`submit_durable_job`（jobs/submit.py:61）幂等 key=sha256(task_type+session+params+owner+org)（33-58）、**入队前原子 claim**（189-209）；`durable_job()` 上下文（worker.py:332）+ watchdog/heartbeat/checkpoint/progress。
- **批次父惯用法已有两个先例**：`app/services/atlas_batch/`（单 durable job 循环 pages，页级 checkpoint，`JobView.page_status ≤21` views.py:96）与 `app/services/series_production/`（frozen plan digest 幂等，成员级 receipts，`member_status ≤50` views.py:139）。
- `JobKind` 为开放 String(20)（lifecycle.py:46-74，DB 无 CHECK）→ 新 kind 纯增量。
- 重试：`DurableJobStore.start_retry`（store.py:1058）+ `POST /tasks/jobs/{id}/retry`（routes/jobs.py:218）按 dispatch_spec.queue 亲和。
- Celery：`task_always_eager = not USE_REDIS`（task_queue.py:75）；队列 profiles `light_cpu|heavy_cpu|high_memory|raster|network|external_io`（geocompute/durable.py:44-59）；geocompute durable 通道明确"不加新任务表、不加第二状态机"（durable.py:1-12 docstring）。
- 复用：`node_reuse_fingerprint` 含 canonicalized params（fingerprints.py:170-200）→ 同参数子实例自动命中 `ReuseIndex`（reuse.py:83），geocompute 两级 `_durable_reuse_hit`（executor.py:2768）+ tile partition cache（partition_cache.py:49，raster 命中需 sha256 复验）。

## B. 模型与参数链（model_authoring）

- 契约：`app/schemas/model_authoring_schema.py` `ModelDocument`（≤16 params/≤32 nodes）、`ModelParamSpec`（8 kinds：number|integer|string|enum|boolean|field|unit|time_window，min/max、choices≤16、unit≤24）。
- `$param:` 链完整：静态 validate（validate.py:376-393）→ compile 烘焙 default（compile.py:99-115）→ 运行时 `validate_param_values`（model_authoring/service.py:50）typed rejects（UNKNOWN_PARAM/REQUIRED_PARAM_MISSING/PARAM_OUT_OF_RANGE/PARAM_NOT_IN_CHOICES/TOO_MANY_PARAMS ≤16）→ `resolve_node_params`（service.py:144-168）→ `run_instance(node_params=...)`。
- 发布版：`ModelAuthoringService.publish_model` → `PackageRegistry.register/publish`（workflow_runtime/registry.py:80/152），package id=`umodel_<slug>`，fingerprint=canonical compile 形态 sha256（compile.py:316）。
- 实例化：`instantiate_model`（service.py:385）→ `require_published` 校验 → 每次 instantiate 新 `workflow_instances` 行；**绑定 session 作用域**：`ModelInstanceBinder.bind_inputs`（bindings.py:42）ref 必须在本 session 可读（跨 session=REF_NOT_FOUND 不泄漏），≤16 refs/次。
- REST：`POST /model-authoring/projects/{pid}/models/{slug}/instantiate`（routes/model_authoring.py:393）+ `POST /instances/{id}/run`（431）；org_quota.enforce_for_principal 在 instantiate 路由（408-415）。
- 输出：node 行 `output_ref/output_fingerprint` + `ReuseEvidence`（contracts.py:228）；实例投影 `projection.instance_projection`（projection.py:24）。**无 per-instance 已解析参数持久化**（node_params 瞬态于 Driver.run）。
- task_data_supply（#2286）：DEMAND_STATES 11 值（requirement.py:45-49）、coverage verdicts COVER_FULL|PARTIAL|DECLARED_ONLY|NONE|UNKNOWN（coverage.py:38-42）、SupplyStep 有 role×candidate×version 指纹（supply_plan.py:98）。

## C. 批次面排重（批次级）

- **无 parameter sweep / batch workflow / parent job / group run 产品概念**（app/+frontend/ 全grep）。data_import "batch"=文件导入批次、SSE batcher、事件 ingest batch 均无关。
- atlas_batch/series_production 是"单 durable job + 成员循环"，不是多实例父对象；export_batch_queue 内存态 max_concurrency=1 不可并行复用。
- geocompute `/plans/runs` 是单 plan 执行面；`/model-authoring` instantiate/run 单实例；`webgis_model_builder_instantiate_run` 工具单实例。

## D. 前端接缝

- Job Center：`frontend/components/sidebar/tasks-tab.tsx`（KIND_LABEL_KEYS :41-48、JobCard :82-120、`use-job-center.ts` 3s bounded poll）。
- Model Builder：`frontend/components/model-builder/model-builder-tab.tsx:95`（run 按钮 :732-738、`useBoundedPoll` :277、run-overlay 9 值 NodeState :1-55）。
- 新面板挂载：`LeftTab` union（lib/store/hud-types.ts:113）+ nav-rail（components/layout/nav-rail.tsx:63-89）+ context-panel（:491/:652 条件渲染）。
- i18n：`frontend/messages/{zh-CN,en-US}/<ns>.json` + `lib/i18n/messages.ts` 登记；门禁 `frontend/test/i18n/key-completeness.test.ts` 6 gates。

## E. 契约/文档/迁移状态

- 路由注册：`app/main.py:1200-1336` 单行 include，`/api/v1` 前缀，中文 tag。
- OpenAPI 快照：`tests/quality/snapshots/openapi.json` 字节等价门（tests/quality/test_api_compatibility.py:1-41，`API_SNAPSHOT_UPDATE=1` 刷新）。
- api-docs：`scripts/gen_api_docs.py` 生成段 + `tests/test_api_docs_drift.py` 字节门。
- scope matrix：`scripts/generate_endpoint_scope_matrix.py` → `docs/dev/endpoint-scope-matrix.csv`（`--check` 门）。
- 迁移：当前单头 `sqv_spatial_query_views`；下一个数字编号 **0111**（`scripts/allocate_migration.py`）；ADR 下一个 **0313**（`scripts/allocate_adr.py`）；watermarks（ownership.json adr 307/migration 103）落后于文件，分配时以 allocator 为准并在 rebase 后重查。
- 测试惯例：`tests/unit/<domain>/`（contract/routes/tools 分文件）、`tests/integration/test_pi_<x>_journey.py`、e2e `frontend/e2e/journeys/jNN-*.journey.ts`；pytest markers heavy/perf/cartography/real_services；Celery 测试用 eager+memory://（tests/jobs/test_job_celery_e2e.py:25-35）。
- Pi 工具注册：`app/tools/__init__.py:13-271` `_TOOL_MODULES` append-only；`ToolRegistry.register` kwargs 集合（registry.py:573-581）；tier=2 交互激活；descriptor 门禁 `check_tool_descriptor_coverage.py`/`check_tool_capability_conformance.py`。

## F. 基线健康（BASE 316d8d1590，本 worktree 实测）

- `pytest tests/jobs tests/test_adr_numbering_contract.py`：**258 passed**（51.24s，exit 0）。
- `pnpm typecheck`：**基线已失败** 3 处 TS2339（`e2e/journeys/j28-query-views.journey.ts:26/31/32`，`mapspec`/`_cartographic_mutation_revision` 属性缺失）→ master 既有问题，非本线回归；后续同命令前后对照。
- `pnpm vitest run`：**基线 50 failed / 6522 passed / 1 expected**（10 个失败文件集中在 map-panel*/geoai-panel/topology-workbench/carto-ir golden/render-work-count）→ master 既有失败；本线新增组件测试必须全绿，且不新增基线失败。
