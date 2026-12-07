# DECISIONS — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

**D1 — slot = 被认领的到期时刻（naive UTC ISO）。** 任务书的幂等键 `schedule_id+slot` 中 slot 取 tick 认领时该行的 `next_run_at` 快照（唯一指认一次触发的自然标识）。`(schedule_id, slot)` 在台账表上唯一——台账行即幂等锁，WP1 与 WP3 共用同一约束，不建第二张表。

**D2 — tick 双通路显式化：`trigger` 注入 = 既有同步路径；缺省 = durable dispatch。** 既有 12 个调度单测全部注入 `trigger=`（同步语义钉扎），保持不变即不破坏；生产（lifespan/Celery 包装）不注入 → 走 durable。run_now 永远同步（WP1 验收项「立即运行绕过 slot」），但台账照记（WP3「立即运行每次触发写一行」）。

**D3 — 幂等键直写而非 build_execution_key。** `submit_durable_job` 的键含 owner/org/session 上下文（JobOrigin contextvar），tick 无该上下文且测试用自己的 sqlite factory——故直接用 `DurableJobStore.create_sync(idempotency_key="wf-schedule:{schedule_id}:{slot}")`，复用 create/认领/重试/清扫全部 durable 机制，只换键的构造点。

**D4 — 续跑复用口径 = 引擎面种子重建（fingerprint 门），不改执行语义。** WorkflowRun 面的复用即 `resume_run`/`rerun_from_step` 既有机制：种子步要求输入数据集指纹相等（漂移 → 拒绝）、capability re-resolution 变化 → 种子失效（ADR-0092 A5）、产物不可重建 → 拒绝。与 V5 节点级 ReuseIndex「指纹相等才复用」同口径但不同面（跨面统计不可能，ADR-0331 D9 已披露）。边界条款明文要求「续跑复用既有 driver / reuse」——不引入第二条复用路径。

**D5 — parent_run_id / resume_from_node 为无 FK 的溯源列。** 与 `WorkflowRun.durable_job_id`、`WorkflowSchedule.last_run_id` 同款惯例（指针非约束；CASCADE 语义已由 workflow 删除链覆盖）。自引用 FK 会给 SQLite create_all/迁移对照增加复杂度而无行为收益。

**D6 — from_node 复用 `/runs/{run_id}/resume` 既有端点（body 加可选 `from_node`）。** 任务书端点形状 `POST …/runs/{run_id}/resume {from_node}` 与现存端点一致——扩展而非新增平行端点（避免同路径双注册）。from_node 有值 → 引擎 `rerun_steps`（该节点+后代失效重跑、上游指纹复用）；无值 → 既有 `resume_run` 语义（含 failed/cancelled 与 allow_rerun）逐位保留。from_node 分支的 run 状态守卫收紧为**仅 failed**（任务书明文）。

**D7 — 错误码映射：节点不存在 / 环 → typed 422；非 failed run → 409。** 422 词表：`NODE_NOT_FOUND`、`CYCLE_DETECTED`、`WORKFLOW_MISMATCH`、`STEP_NOT_IN_DIFF`、`PEER_PARAMS_UNAVAILABLE`。非 failed 状态拒绝沿用 resume 面既有 409 前置条件冲突语义（_engine_conflict），不新造 422 词。

**D8 — 两次续跑幂等 = 存在同 (parent_run_id, resume_from_node) 的非 failed 子 run → 直接返回该子 run。** 同步执行面下第一次续跑返回时子 run 已终态：completed → 复用返回；failed → 视为新一次可续跑请求创建新子 run（重试语义，诚实）。仅 blocked/running 并发态与 completed 视为幂等命中。

**D9 — 时间序列口径与窗口聚合逐字段一致、按桶独立降级。** 每桶独立计算 run_count/success_rate/p50/p95/reuse 代理（reuse 代理在桶内 <2 样本 → null）；bucket ∈ {hour, day}（UTC 桶界）；window 上限 365 天不变；非法 bucket → 422（typed 词表 `INVALID_BUCKET`）。响应模型 additive（bucket/series 新字段，默认空）→ OpenAPI BREAKING=0。

**D10 — 轮换宽限 = hooks 行内双摘要字段，不动验签主路径结构。** `grace_secret_sha256` + `grace_until` 存钩子行（单行原子轮换）；验签先试当前摘要，失败且宽限未过 → 试 grace 摘要。宽限过后 grace 字段不再命中（惰性：不主动清列，读路径判时间即可——无清扫任务）。重复轮换：grace 字段被当前摘要覆盖（旧宽限立即失效，诚实且简单）。`rotated` 事件入 deliveries：delivery_id=`rotate-{uuid}`、sig_sha256=sha256("rotate:"+新摘要)（满足 (hook_id, sig) 唯一且每次轮换唯一）。

**D11 — 引擎改动最小化 + additive。** `workflow_engine.py` 不在本目标所有权清单——改动限定为：`_execute` 两个可选溯源参数、`resume_run`/`rerun_steps` 传参、`rerun_from_step` 单步委托新泛化函数 `rerun_steps`（不传 arg_overrides 时逐位等价既有行为，既有 rerun 路由测试为回归网）。

**D12 — 新路由文件而非 project.py 大改。** rerun-diff 端点放新文件 `app/api/routes/workflow_run_recovery.py`（tag `workflow-runtime` → scope 矩阵已有映射）；project.py 仅 resume 端点加 from_node 分支（约 10 行，调 run_recovery 的 offloaded 校验助手）。原因见 DEDUP_MATRIX。
