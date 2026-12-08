# ADR-0331 — 工作流调度与触发：定时调度器（cron/interval + misfire）、Webhook（HMAC 摘要密钥 + 防重放）、模板行执行治理、运行指标面板

**Date:** 2026-12-06
**Status:** 已实现
**Branch:** `zcode/p4-workflow-schedules-webhooks-metrics-20261206-c8b93d7b`
**Baselines:** ADR-0324（运行对比 / 模板库）· ADR-0317（工作流编辑器）· `origin/master` `c8b93d7b4`

## Context

工作流运行时补「何时运行、由谁触发、跑得怎样」三块：

1. **无调度**：工作流只能手动 POST run；仓内无 Celery beat（`beat_schedule` 0 命中、compose 无 beat 服务、`task_always_eager=not USE_REDIS`），最近的周期任务范式是 lifespan `_periodic_*` asyncio 循环。
2. **无 Webhook**：外部系统无法以编程方式触发工作流；仓内有免登录 webhook 先例（`POST /spatial-events/webhook`，HMAC 只签 body、无时间窗——security F-14 自承）与 `bounded_webhook` 8 KiB 限额设施。
3. **评审残余两项**（ADR-0324 PR body :42/:48）：模板行（`workflows.created_from_session == "workflow-template"` 哨兵）可经既有 POST run 直接执行；对比 peer 选择限于已加载首页。
4. **无运行指标 HTTP 面**：`workflow_runtime/metrics.py` 只有 dispatch gauge（V5 instance 面的进程容量），WorkflowRun 数据面无聚合出口。

硬边界（实测）：`WorkflowRun` 的唯一创建+执行入口是 `WorkflowEngine.execute_workflow_run`（`workflow_engine.py:945`，`_execute` 内建行）；`workflow_runtime/driver.py` 驱动的是 V5 `workflow_instances` 体系，与 `workflow_runs` 不同面；SQLAlchemy 2.0.57、lock 无 croniter/apscheduler、tzdata 2026.6 在 lock。

## Decision

### 1. 定时调度器：单一 tick 通路（不建第二调度器）

- 新表 **`workflow_schedules`**：workflow_id（FK CASCADE）、kind ∈ {cron, interval}、expr、IANA timezone、misfire ∈ {skip, run_once}、inputs_json、enabled、next_run_at、last_run_at/last_run_id（调度→运行溯源指针）；索引 `(enabled, next_run_at)`。
- **tick 两阶段**：① 单事务 `SELECT … WHERE enabled AND next_run_at <= now ORDER BY next_run_at LIMIT 16` + `with_for_update(skip_locked=True)` 认领（PG 行锁使多 worker 只认领一次；SQLite 方言忽略该子句——可观察的「只触发一次」由先提交者推进 next_run_at 保证，PG 语句结构由测试钉住）；② 锁外触发 run（慢操作绝不持锁），run id best-effort 回填。
- **misfire 语义**（分钟粒度判定 tick 循环的秒级延迟不算错过，否则分钟级 cron 会被 skip 策略饿死）：到期行之后到 now 之间没有**已完全过去**的到期时刻 → 正常触发；有 → `skip` 丢弃全部错过次数直接快进，`run_once` 只补跑一次再快进。快进目标一律 = 严格晚于 now 的下一时刻。
- **cron 解析零新依赖**：标准库自实现 5 字段子集（`*`、`*/n`、`a-b`、`a-b/n`、列表；DOM/DOW 均受限取 OR——Vixie 语义；DOW 7=周日）；时区 `zoneinfo`（tzdata 在 lock）；库内时间 naive UTC（store 同款）。
- **执行通路唯一**：tick 认领后调 `WorkflowEngine.execute_workflow_run`（线程内 SessionLocal + `run_sync` 持久 loop，与 POST run 路由同款纪律）。两条调用通路共用同一 `tick`：lifespan `_periodic_workflow_schedule_tick`（`GIS_WORKFLOW_SCHEDULE_TICK_S` 可调、0=关、先 sleep 后 tick）+ Celery 任务包装（独立轻模块 `schedule_tasks.py`，避免 API 进程/单测背 celery 重链）。pause=enabled 冻结；resume 从现在重算 next_run_at（暂停期不补跑）；run_now 不动 next_run_at（不改既定节拍）。
- REST：`/projects/{p}/workflows/{w}/schedules`（POST/GET/PUT/DELETE + `pause/resume/run-now` 动作），守卫沿用 `get_project_with_auth`/`get_project_for_write` → 404 不泄漏；response_model 全配。

### 2. Webhook：摘要即密钥（keyed digest）+ 唯一约束防重放

- 新表 **`workflow_webhook_hooks`**（token_sha256 唯一、secret_sha256、algo=`hmac-sha256`、enabled）与 **`workflow_webhook_deliveries`**（delivery_id 唯一、status、run_id 台账）。
- **摘要即密钥**：签名密钥 = `sha256(secret)` 的 32 原始字节——服务端只存 secret 摘要即可验签（任务书「secret 摘要」与 HMAC 可验证性的唯一交点）；调用方持有明文 secret 自行 sha256 派生同款密钥。secret/token 明文只在创建响应出现一次。摘要泄露的伪造面与明文存储等价，但避免明文库内复用风险。
- **签名格式**：`X-Webhook-Signature: t=<epoch>,v1=<hex>`，`hex = HMAC-SHA256(key, f"{ts}.{raw_body}")`；`compare_digest` 常量时间比较；时间窗 ±300s（仓内自实现，F-14 缺口的补齐）。
- **防重放（review P1-1 强化）**：delivery 台账两条唯一约束——`delivery_id`（调用方幂等键）与 **`(hook_id, sig_sha256)`**（已签名材料指纹，sig_sha256 = sha256(hook_id + v1 签名)）：改 header 的 delivery id 重放同一签名同样 409；未带 id 时服务端从签名摘要派生 `auto-{sig_hash[:32]}`（精确重放派生同一 id）。insert-first 捕获 IntegrityError = 409，无检查-再插入竞态。
- **端点**：`POST /api/v1/hooks/workflows/{token}` 免登录（签名即凭证；仓内无全局鉴权中间件，路由不挂 user 依赖即免登录，`spatial-events/webhook` 先例）；校验顺序 token(404 不泄漏) → 签名(401) → 时间窗(403) → 重放(409) → enabled(403) → 模板治理(409) → 触发 202 + run_id。body **流式**限额 8 KiB（Content-Length 预检 + 计数 receive 截断——`BoundedWebhookRoute` 仅对 path 以 /webhook 结尾的路由生效，本路由不匹配故自行实现同强度设施；免登录面叠加全局 RateLimit 240/min/IP）；验签用原始字节；async 路由内 sync ORM 经 `to_thread` + 可覆盖的**会话工厂依赖**（#565 纪律；依赖返回工厂而非实例——review P0-1 教训记入 docstring）。
- 管理面（认证 + 写守卫）：`POST/GET/DELETE /projects/{p}/workflows/{w}/hooks`；投影永不回流明文与摘要。

### 3. 模板行执行治理（统一口径）

- POST run 对模板行返回 typed 409 `template_requires_instantiation` + `instantiate_endpoint` 提示（`project.py:401` 守卫，to_thread 会话）；调度创建与 webhook 触发同样拒绝模板行（`TEMPLATE_REQUIRES_INSTANTIATION`）——三个入口同一哨兵判定 `is_template()`。
- 对比 peer 扩展：`GET /projects/{p}/runs` 加 `q`（run id 前缀 / workflow 名，LIKE 通配符转义）与 `status` 过滤（词表 422）；前端 peer 选择加搜索 + 「加载更多」（复用 `loadMoreRuns` 同 q 续页）。对比端点本就接受任意两 run id，不动。

### 4. 运行指标（诚实降级）

- `workflow_run_metrics(db, workflow_id, window_days)` 纯 SQL 读 + Python 百分位（双侧窗口界）：run_count、success_rate（completed/(completed+failed)，分母 0→None）、p50/p95 ms（`completed_at-started_at` 线性插值，无样本→None）、failure_reasons（error_message 首行截断 top5）、window_days。
- **reuse_hit_rate = 窗口内 run_fingerprint 与更早 run 重复的比例**（样本 <2 → None）：WorkflowRun 面没有 V5 节点级 reuse 证据（`workflow_instance_nodes.reuse` 属 instance 体系不可跨面统计），取指纹重复率作「结果复用」的可计算代理——这是**定义选择**，不与 V5 reuse 指标混同。
- 暴露：`GET …/workflows/{w}/metrics`（response_model 全配）；前端「指标」标签：原生 SVG 条形（零依赖）+ `role="img"` 文字摘要 + 数据不足诚实文案。

### 5. 前端与旅程

- `lib/workflow/{schedules,metrics}.ts`：API 边界 + 纯函数（cron 形状校验与后端子集一致——前端只做即时文案，权威判定在后端 422）；`SchedulePanel`（列表/新建/编辑/暂停/恢复/立即运行/删除/下次运行 + cron 即时校验）、`MetricsPanel`（SVG 条形 + 摘要）、入口 `components/sidebar/workflow/schedule-metrics-tabs.tsx`（tablist 键盘 Left/Right 漫游）挂工作流详情视图。
- i18n：新命名空间 `workflowSchedule`（zh-CN/en-US 同键集，key-completeness 强制）+ `workflowEditor.run.templateBlocked` 扩键 + sidebar 对比搜索三键。
- 旅程：vitest 28 个（面板行为/校验/键盘/治理 409 判定/对比搜索分页）；Playwright j64（创建调度 → 立即运行 → 指标 run_count 0→1，mock 档有状态路由）。

## Consequences

- **边界内**：不建第二调度器（tick 语义唯一）；不做跨项目共享调度、SLA 告警、OAuth 回调型 webhook；不改 Workflow 执行语义（触发 = 既有 POST run 同款引擎入口）。
- **同步触发的取舍**：webhook/调度触发与 POST run 一致为同步执行（202 + run_id 在 run 创建完成后返回）——「立即 202 异步返回」需要拆 engine 的创建/执行熔点，属改执行语义，越界。长 run 的 webhook 调用方超时风险在 API 文档标注。
- **迁移**：`0115_workflow_schedules_hooks_deliveries`（三表合一、纯 create_table、0110 幂等模板），`down_revision=0114`，heads 恰 1。
- **后续可评估**（不在本波）：调度触发的 durable job 化（当前与 POST run 同步语义）；webhook secret 轮换端点（当前轮换 = 删钩子重建）；调度执行历史的独立台账（现在只有 last_run_id 指针）。
