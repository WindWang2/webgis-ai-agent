# ADR-0334：工作流运行时 v3：调度触发 durable job 化、Webhook 密钥轮换、执行历史台账、失败节点续跑、对比差异重跑、指标时间序列、模板实例化校验

**Date:** 2026-12-08
**Status:** 已实现
**Branch:** `zcode/p4-workflow-runtime-v3-resume-history-20261207-4a73b678`
**Baselines:** ADR-0331（调度 / Webhook / 指标 v1）· ADR-0324（运行对比 / 模板库）· `origin/master` `4a73b6787`

## Context

ADR-0331 落地「能调度、能触发、能看指标」后，PR body 明示三项后续：调度触发 durable job 化（当前同步触发 at-most-once，认领后触发失败 = 该次执行丢失）；webhook secret 轮换端点（当前轮换 = 删钩子重建，调用方断链）；调度执行历史台账（当前仅 `last_run_id` 单指针）。此外：失败 run 只能整跑重放（`resume_run` 无节点锚点）；RunCompare 差异无法一键重跑；指标只有窗口标量（无趋势）；模板实例化无参数校验（错误要到运行时才暴露）。

## Decision

### 1. 调度触发 durable job 化（WP1）

- **slot 语义**：slot = tick 认领时的到期时刻（naive UTC ISO，秒级）——唯一指认一次触发的自然标识。幂等键 = `wf-schedule:{schedule_id}:{slot}`（直写 `analysis_tasks.idempotency_key`，不经 `build_execution_key`——后者混入 owner/session 上下文，tick 无该上下文且测试用自有 sqlite factory）。
- **双通路显式化**：`tick` 缺省投递 durable job（新模块 `schedule_jobs.dispatch_schedule_fire`：`DurableJobStore.create_sync` → pending→queued 原子认领 → Celery `apply_async` → 回填 celery_task_id）；注入 `trigger=` 保留既有同步通路（既有单测钉扎面）。`run_now` 永远同步（绕过 slot 节拍语义），台账照记。lifespan 与 Celery 包装两条调用通路共用同一 tick，不构成第二调度器（ADR-0331 D2 延续）。
- **worker 体**：`schedule_tasks.workflow_schedule_fire` 在 `durable_job()` 上下文（认领 CAS / 心跳 / 重复投递 AlreadyFinished 守卫）内经同一 `_default_trigger` 建 run，`finish_job` 显式落成功终态；台账收尾 triggered/failed。重复投绝不改写台账。
- **恢复面继承 durable 设施**：worker 崩溃 → lifespan `_periodic_stale_job_sweep` 把心跳丢失的 running 收敛 stale → `start_retry` 重派（上限 max_retries=3）；失败 job 释放幂等键允许显式重跑，台账行 failed + error_code 保留证据。
- **at-most-once 缺口闭合**：投递后执行失败不丢 slot（job 行持久化 + 重试）；同步通路保留 at-most-once 语义并如实披露（台账 failed 行为账目）。

### 2. Webhook 密钥轮换（WP2）

- `POST /projects/{p}/workflows/{w}/hooks/{hook_id}/rotate`：新 secret（一次性明文返回），旧摘要移入 `grace_secret_sha256` + `grace_until`（默认 10 分钟，单行原子轮换）。验签先试当前摘要，失败且宽限未过 → 试 grace 摘要（命中即接受）；宽限后旧签名与其他错误签名同判 INVALID_SIGNATURE（不泄额外信号）。重复轮换：grace 字段被当前摘要覆盖（上一轮宽限立即失效，无叠层语义）。
- 轮换事件入 deliveries 台账：`delivery_id=rotate-{uuid}`、`status=rotated`、`sig_sha256=sha256("rotate:"+新摘要)`（满足 (hook_id, sig) 唯一且每次轮换唯一）。
- 宽限字段惰性失效（读路径按时间判定，无清扫任务）。

### 3. 调度执行历史台账（WP3）

- 新表 **`workflow_schedule_runs`**（schedule_id FK CASCADE、slot、run_id、status ∈ {pending, triggered, failed, skipped}、triggered_at、error_code；唯一 `(schedule_id, slot)` + 索引 (schedule_id, triggered_at)）。唯一约束与 durable 幂等键互为第二道锁——同一到期时刻重复投递只可能存在一行。
- tick 认领事务内写 pending 行（调度行行锁使并发同 slot 写者不存在；SQLite 顺序化前提下成立）；触发阶段收尾 triggered/failed。`GET …/schedules/{schedule_id}/runs?limit=&offset=`（response_model，triggered_at 倒序，limit≤100）；前端调度面板加「历史」子标签（调度选择 + 分页列表 + 状态徽标 + error_code）。

### 4. 失败节点续跑（WP4）

- `POST /projects/{p}/runs/{run_id}/resume` body 增可选 `from_node`：有值 → 引擎 `rerun_steps`（该节点+后代失效重跑；上游已完成步骤按既有指纹门种子复用：输入数据集指纹漂移拒绝、capability re-resolution 变化失效、产物不可重建拒绝——**续跑复用既有引擎复用机制，不引入第二条复用路径**，与 12-06 P2 修复后的复用口径同源）；无值 → 既有 `resume_run` 语义逐位保留。
- 守卫（offloaded 预检）：仅 `failed` run（否则 409 RUN_NOT_RESUMABLE）；from_node 存在（422 NODE_NOT_FOUND）；全图无环（422 CYCLE_DETECTED）。幂等（D8）：同 (parent_run_id, resume_from_node) 的非 failed 子 run 存在 → 直接返回该子 run（completed 复用、在途不双跑；failed 视为新一次可续跑请求）。
- **血缘**：`workflow_runs` += `parent_run_id` / `resume_from_node`（无 FK 溯源指针，同 durable_job_id 惯例）；`WorkflowRunResponse` 增补两字段（additive）。`_execute` 增可选参数落行；`resume_run` 传 parent；`rerun_from_step` 泛化为 `rerun_steps(from_steps 集合, arg_overrides)`（单步调用逐位等价既有行为，既有 rerun 路由测试为回归网）。

### 5. 对比差异重跑（WP5）

- `POST /projects/{p}/runs/{run_id}/rerun-diff {peer_run_id, step_ids}`：`diff_runs` 取选中 step_changes；以 peer run 的 manifest args 改写选中步骤（`arg_overrides` → 引擎 `rerun_steps`）；受影响集 = 选中步 ∪ 后代，上游按指纹门种子复用；参数变化经指纹传导自然重算。子 run 的 graph_snapshot 如实记录改参后的图（`_revision_or_snapshot(prefer_prior_revision=False)` 落 throwaway revision——INV-SNAP1：run 自描述实际执行的图）。
- 守卫：两 run 同项目且**同 workflow**（422 WORKFLOW_MISMATCH）；选中步必须在差异集内（422 STEP_NOT_IN_DIFF——不做无差异重跑）；peer manifest 缺 args → 422 PEER_PARAMS_UNAVAILABLE（诚实降级，不编造参数）。

### 6. 指标时间序列（WP6）

- `workflow_run_metrics_series(db, workflow_id, window_days, bucket∈{hour,day})`：同一窗口按 UTC 桶界切分，每桶独立套用窗口聚合口径（run_count / success_rate / p50 / p95 / reuse 代理；桶内样本不足诚实降级 null）；序列含空桶（连续、run_count=0）。窗口钳制 365 天；hour 桶窗口钳 30 天（有界响应 ≤720 桶）。非法 bucket → 422 INVALID_BUCKET。
- `GET …/metrics?bucket=`：响应 additive（`bucket` + `series[]`）；不带 bucket 参数时响应零变化（bucket=None、series=[]）——BREAKING=0。前端指标面板新增原生 SVG polyline（`role="img"` + aria-label 摘要 + 峰值桶文案；零新依赖；空序列/单点不渲染，不编造形状）。

### 7. 模板实例化校验面板（WP7）

- 模板 wire += `inputs_schema`（原样投影）；`instantiate` 请求 += 可选 `param_values`：服务端按模板 schema 权威校验（必填 / type ∈ {string, number, integer, boolean} / enum / unknown 键拒绝；非法 → 422 TEMPLATE_PARAMS_INVALID + 字段级错误），合法值落草稿 `graph_spec.metadata.param_values`（编译器与引擎不读取该键——运行时输入仍以 POST run 的 input_bindings 为准，本键只是实例参数默认值存证）。
- 前端 `validateTemplateParams` 纯函数（同规则同错误词表）：声明了参数的模板先渲染表单，校验失败不发请求并显示字段级错误；无参数模板保持一键实例化。i18n `workflowEditor.templates.*` 两语种同键集。

### 8. 旅程

Playwright j68（mock 档有状态路由）：创建调度 → 立即运行（mock 首跑失败）→ 历史台账行出现 → from_node 续跑（血缘断言）→ 指标折线出现；registry 末尾注册 1 行。

## Consequences

- **边界内**：不建第二调度器（tick 语义唯一）；不做跨项目共享调度、SLA 告警、OAuth 回调型 webhook；不改 Workflow 执行语义（续跑/差异重跑复用既有 driver 面的 `_execute` 与指纹门复用，V5 instance 面不接入）。
- **迁移**：`0116_workflow_schedule_runs_run_lineage`（纯 create_table/add_column，幂等守卫，down_revision=0115，heads 恰 1）。
- **诚实披露**：from_node 续跑目前 API-first（run inspector 的「续跑」按钮走无锚点恢复，逐位保留）；from_node 的 UI 入口不在本波所有权面，j68 经页面 fetch 直驱 mock 路由断言血缘。台账 `skipped` 状态为词表预留（当前 misfire-skip 不写行）。
- **后续可评估**（不在本波）：台账 `skipped` 行写入；from_node/run-diff 的编辑器 UI 入口；时间序列多指标折线（成功率/延迟）。
