# DECISIONS — P4 工作流调度与触发（ADR-0331 前置决策记录）

依据：subagent A（调度执行器接入点审计）、subagent B（Webhook 安全与指标暴露审计）只读审计 + 亲自实测。

## D1 「复用既有 driver」的落点 = `WorkflowEngine.execute_workflow_run`
`workflow_runtime/driver.py` 驱动 V5 `workflow_instances` 表（`Driver.run`，driver.py:131），**不创建 WorkflowRun**。全仓唯一 WorkflowRun 创建+执行入口是 `WorkflowEngine.execute_workflow_run`（workflow_engine.py:945，run 行建于 `_execute`:518）。调度 tick 与 webhook 触发都走它（offload 线程 + 独立 `SessionLocal()`，照 `project.py:55-114` `_run_workflow_engine`/`_get_project_for_write_offloaded` 范式）。`resume_run`/`replay_run` 均要求既有 run，不可用作触发器。V5 driver 不接入、不复制。

## D2 调度执行器 = lifespan 周期任务 + Celery 任务包装，单一 tick 通路
无 Celery beat（0 命中、compose 无 beat 服务、`task_always_eager=not USE_REDIS`）。范式：lifespan `_periodic_workflow_schedule_tick` asyncio 任务（照 `main.py:749-769` `_periodic_workflow_recovery_sweep`：sleep(env) → tick，CancelledError 透传，异常 warning 不死）+ shutdown cancel（main.py:564-569 同款）；另注册 Celery 任务 `workflow_schedule_tick`（`task_queue.py` include 列表追加模块）供 beats/运维显式调用。全仓 tick 逻辑唯一（`schedules.tick`），两条调用通路不是两个调度器。

## D3 cron 解析 = 标准库自实现 5 字段子集，零新依赖
lock 无 croniter/apscheduler（grep 证实）；celery 5.6.3 虽有 `crontab_parser` 但引 celery 进调度核心属过度耦合。自实现 `*`、`*/n`、`a-b`、`a-b/n`、逗号列表；DOM 与 DOW 均受限时取 OR（Vixie 语义）；`compute_next_run` 用字段集约束候选推进（分钟→时→日→月逐级前进，上限 366 天迭代数有界，实际按字段跳跃实现）。时区 `zoneinfo.ZoneInfo`（仓内 10+ 处先例，lock 有 tzdata 2026.6）；库内时间 naive UTC（store.py `_utcnow` 同款）。

## D4 SKIP LOCKED：`.with_for_update(skip_locked=True)`，仓内首例
SQLAlchemy 2.0.57；SQLite 方言自动忽略 FOR UPDATE 子句（不报错）——docstring 注明 PG-only 锁语义（与 store.py:220-228 方言分支纪律一致）。并发测试以 SQLite 双事务交替 + 「先提交者推进 next_run_at」验证只触发一次的可观察语义；再以语句结构断言（检查查询带 skip_locked）钉住 PG 行为。

## D5 Webhook 安全设计
- **签名**：`X-Webhook-Signature: t=<epoch>,v1=<hex>`；`hmac_sha256(f"{ts}.{raw_body}", secret)`；`compare_digest`（`app/core/signing.py::hmac_equals` 先例，`main.py:966` bearer 同款）；时间戳窗口 ±300s。仓内无时间窗先例（spatial_events 只签 body，F-14 自承），本目标自实现。
- **防重放**：`workflow_webhook_deliveries.delivery_id` 唯一约束 + insert-first 捕获 IntegrityError = 409（无 TOCTOU）。
- **token/secret 只存 sha256 摘要**；明文一次性返回（创建响应）。token 查找：`sha256(token)` 精确匹配（token 高熵随机 32B，摘要查找无降速风险）。
- **免登录路由**：仓内无全局鉴权中间件（add_middleware 列表无 auth），路由不挂 `get_current_user` 即免登录（`POST /spatial-events/webhook` 先例）。body 手工限额 ≤8192（BoundedWebhookRoute 只对 `/webhook` 结尾路径生效，本路由 path 不匹配，须手工）；HMAC 验签用原始字节。
- **校验顺序**：token（sha256 无命中 → 404 不泄漏）→ 签名（401）→ 时间戳（403）→ 重放（409）→ hook enabled（403）→ workflow 模板行（409 治理）→ 触发。

## D6 错误信封与 response_model
全部 JSON 端点挂 response_model（`test_response_model_coverage.py` 强制，含 202 端点；202 先例 `geocompute.py:246`）。typed 冲突走 HTTPException detail dict → 全局信封包进 `data`（`test_error_envelope.py`）。守卫 404 不泄漏存在性（`get_project_with_auth`/`get_project_for_write` → 404）。

## D7 scope 矩阵与快照
- 新域规则：`DOMAIN_RULES["hooks"] = ("workflow:read", "workflow:write")`（生成器对未知首段 fail-loud，必须先加规则再生成）；schedules/metrics 端点在 `projects` 域自动推导（projects:read/write）。
- 快照刷新为必做步骤：OpenAPI 快照对 additive 也红（`API_SNAPSHOT_UPDATE=1`），字段契约快照同（`API_CONTRACT_FIELDS_UPDATE=1`）。

## D8 模板行治理口径
哨兵 `created_from_session == "workflow-template"`（`templates.py::is_template`）在 POST run（`project.py:401`）预查命中 → 409 `{"error": "template_requires_instantiation", "instantiate_endpoint": ...}`（typed detail dict 范式，`map_comparison_scene.py:55-61` 同构）。仅拦 POST run；调度/webhook 触发同样先查模板行（同守卫函数复用），保证治理口径统一。

## D9 运行指标定义（workflow_runs 数据面）
`metrics.py` 追加纯函数（既有 dispatch gauge 不动）：窗口内 run_count、success_rate（completed/(completed+failed)，分母 0 → None 诚实降级）、p50/p95 ms（`completed_at-started_at`，无样本 → None）、reuse_hit_rate（窗口内 `run_fingerprint` 与更早 run 重复的比例——WorkflowRun 面无 V5 节点级 reuse 证据，`workflow_instance_nodes.reuse` 属 instance 体系不可跨面统计；取指纹重复率作「结果复用」的可计算代理，<2 样本 → None）、failure_reasons[]（error_message 前缀归一化 top5）、window_days 回显。

## D10 治理/分页触点收敛
- `GET /projects/{project_id}/runs` 加 `q`（run id 前缀 / workflow 名模糊，参数化 + LIKE 转义）与 `status` 过滤（词表校验 422）；`ProjectService.list_workflow_runs` 加同名参数（默认 None 不改既有行为）。
- peer 对比端点不动（本就接受任意两 run id）；前端 peer 选择从已加载首页扩展为「搜索 + 加载更多」（复用 `loadMoreRuns` + 新搜索参数）。

## D11 文件触面
新建：`app/services/workflow_runtime/{schedules,webhooks}.py`、`app/api/routes/{workflow_schedules,workflow_hooks}.py`、`app/schemas/workflow_schedule_schema.py`、`tests/unit/workflow_runtime/test_p4_{schedules,webhooks,metrics,governance,run_pagination}.py`、`frontend/lib/workflow/{schedules,metrics}.ts`、`frontend/components/workflow/{schedule,metrics}/**`、`frontend/messages/{zh-CN,en-US}/workflowSchedule.json`、`frontend/e2e/journeys/j64-workflow-schedule.journey.ts`、迁移 `0115_*.py`、ADR-0331。
修改：`app/models/project.py`（3 模型 + `__all__`）、`app/api/routes/project.py`（POST run 守卫 + list_runs q/status）、`app/services/project_service.py`（list_workflow_runs 参数）、`app/services/task_queue.py`（include 1 模块）、`app/main.py`（include_router×2 + lifespan 周期任务，尾部 E402 惯例）、`scripts/generate_endpoint_scope_matrix.py`（DOMAIN_RULES 1 行）、`docs/dev/endpoint-scope-matrix.csv`（生成）、快照×2（生成）、`frontend/lib/i18n/messages.ts`（5 处最小注册）、`frontend/lib/api/project.ts`（runs 查询参数类型）、`frontend/components/sidebar/workflow/run-inspector.tsx`（peer 分页搜索，如触面最小化需要）、`frontend/components/sidebar/project-tab.tsx`（标签入口）、CONTEXT.md、UBIQUITOUS_LANGUAGE.md。
不触：`workflow_runtime/{reuse,fingerprints}.py`、`workflow_compiler/**`、`CHANGELOG.md`、`.github/**`、`tests/quality/**`、atlas/Pi/P5 面、`frontend/package.json`/`pnpm-lock.yaml`。
