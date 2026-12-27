# ADR-0359：工作流通知投递强化——在途发送恢复 / 按工作流维度的可靠匹配 / 入队失败自愈 / 投递健康视图 / 签名固定向量

**Date:** 2026-12-20
**Status:** 已实现
**Branch:** `zcode/p5-notification-delivery-hardening-20261220-345d3c4a`
**Baselines:** ADR-0356（通知出站——本 ADR 修其如实披露的三个残余并补可观测性）· ADR-0341（通知事件总线）· ADR-0202（出站策略，只读消费不变）· origin/master `345d3c4aa`

## Context

ADR-0356 落地了通知出站（订阅 / 签名 Webhook / 投递账本 / 重试），其
PR_BODY 如实披露三个残余：

1. **worker 在发送途中崩溃** → 投递行滞留 `delivering`，手动重投是唯一
   恢复路径（超龄 `STUCK_DELIVERING_S=120` 才可被手动重投取代）；
2. **按工作流过滤**依赖事件载荷里的 `workflow_id` 键——SLA 载荷有、
   预算与模板载荷没有：workflow 维度订阅对无键事件恒不匹配
   （`_matches` 语义：键缺失 → `None ≠ 订阅值` → False）；
3. **投递入队失败**（`_enqueue_celery` 旁路吞异常）→ 行在账但无任务，
   手动重投兜底。

同时缺投递可观测性（成功率 / 失败原因 / 滞留 / 下次重试），接收方文档
缺一组可直接照抄自测的签名固定向量。

## Decision

### WP1 在途发送的恢复（租约 + 清扫器）

1. **租约复用 `updated_at`**（不加列）：认领即原子刷新
   `updated_at`（ADR-0356 条目 13），`delivering` 行在途期间无其他写手；
   租约时长 = 既有 `STUCK_DELIVERING_S=120`（连接 5s + 读取 10s 超时
   上限的双份余量；与手动重投的超龄判定同源——单一事实源）。
2. **认领即提交（独立 review P1-1 清偿——本 ADR 初版的幻影租约纠正）**：
   初版沿用 ADR-0356「`deliver_one` flush-only、任务体尾部 commit」的
   分层，但那使认领+发送+回写处于**同一事务**——worker 崩溃即整体
   回滚，行回到 pending/retrying，`delivering` 在生产中**永不可持久**，
   租约/清扫器/超龄手动重投全是幻影。纠正：`deliver_one` 认领 UPDATE
   后**立即 commit**（租约落盘），发送，回写后再次 commit。崩溃窗从
   「回滚到 pending（靠 broker acks_late 重投）」变为「持久 delivering
   → 清扫器 120s 后接管」——两条恢复路径都真实可达。行锁语义同时
   保证：在途回写事务未结束时，清扫器的接管 UPDATE 必然等待（竞态
   序列化由 DB 给出，强于顺序模拟）。
3. **清扫器** `sweep_stuck_deliveries`：目标
   `delivering ∧ updated_at < now−120s`（**staleness 与 status 都进
   WHERE**——redeliver 超龄取代同款竞态安全）；动作 = 条件转移
   `retrying` + 原因码 **`lease_expired`**（词表新增；既有结果字段
   last_error/last_http_status 原样保留——「结果未知」诚实语义，绝不
   伪造一个失败）→ `enqueue(id, 0)` 交**既有重试链**再投。
4. **同 row id 重投**（与手动重投的换 id 新链不同）：崩溃恢复必须保持
   `X-WebGIS-Delivery-Id` 稳定——目标语义「接收方以投递标识去重，重复
   投递安全」只在 id 不变时成立。attempt_count 随每次认领递增，
   `MAX_ATTEMPTS` 封顶语义由 `deliver_one` 既有逻辑保持：崩溃于末次
   尝试（第 5 次）的行恰好**再投一次**后终态（测试钉扎 attempts=6）。
5. **回写竞态不变量**：`deliver_one` 全部结果回写改为**条件 UPDATE**
   （`WHERE id ∧ status='delivering'`——`_writeback` 助手）。两种交错：
   - 真实回写先落（终态）→ 清扫 WHERE 不命中，**零覆盖**；
   - 清扫先转移 → 迟到回写 0 行命中不落，行由重投链给出真实结果；
   - 清扫任务迟到 → 认领门排除终态，skipped。
   失败重试路径回写未落（被清扫接管）时**不再入队**——链面保持单一
   属主（认领门虽兜底，不制造双发分叉）。outcome 增
   `result_landed` 字段如实披露回写是否落账（所有写回路径一致携带）。
6. **接线**（仓内无 beat 纪律不变）：celery 任务
   `workflow_notification_delivery_sweep`（外部 cron 同通路）+
   main.py lifespan 周期循环（镜像 `_periodic_stale_job_sweep` /
   recovery sweep 先例；`GIS_WORKFLOW_NOTIFICATION_SWEEP_S` 默认 60s，
   ≤0 关闭；shutdown 取消；条件更新多副本安全；连接级失败同入
   fail-open——任务体对 broker/DB 全异常面吞掉）。

### WP2 按工作流维度的可靠匹配（载荷补齐，匹配语义零改动）

6. **`_matches` 一个字不改**。变的只有数据完整性：
   - **预算阈值事件**（`budgets._emit_budget_notifications`）：payload
     补齐 `workflow_id`（批量回查 `WorkflowBudget.workflow_id`——事件行
     无该列；project 口径 = None）。键集 9 键，测试钉住；
   - **模板新版本事件**（`template_subscriptions.fire_version_available`）：
     payload 补齐 `workflow_id` + **类型化原因** `workflow_id_reason`：
     domain=workflow 时模板行即 Workflow 行（`publish_workflow_template`
     以 row.id 为 source_template_id）→ `workflow_id = source_template_id`
     + `template_workflow_bound`；其余域（atlas）无工作流归属 →
     `workflow_id = None` + `template_not_workflow_bound`。键集 10 键；
   - **SLA 事件**：零改动（载荷本带 workflow_id；scope=project 时
     None——按工作流订阅不匹配的行为**前后一致**）。键集 8 键钉住。
7. **匹配行为纠错（非扩张）**：预算事件由「无键不匹配」变为「按其
   工作流匹配」——订阅作者的过滤意图（只收该工作流）首次真正生效；
   无 workflow 过滤的订阅行为不变（全投）；其他工作流的预算事件仍不
   匹配。此纠错写入本 ADR 作为唯一记录，无兼容开关。

### WP3 入队失败自愈（有界）

8. **迁移 0128**（集成期重编——初版取 max+1 为 0127，与 P4/ADR-0358 已领号的 0127 撞号；按迁移协议 §6「后写一方重编号」改为 0128、挂 `0127_python_workbench_v4` 之后，`migrations/.alloc.json` 补登记段位与预留。本波未走领号即写文件，责任在本波）：`workflow_notification_deliveries`
   加 `self_heal_count` Integer NOT NULL `server_default '0'`——自愈
   次数的持久计数（「次数有上限」需跨扫描持久；任务侧计数不可得，
   因为任务根本没起来）。
9. **扫描** `requeue_unattempted_deliveries`：目标
   `pending ∧ attempt_count=0 ∧ created_at < now−60s ∧
   self_heal_count < 3`（首发等待窗 = countdown 5s 的 12 倍余量）；
   **预算先扣**（条件 UPDATE `self_heal_count+1`，rowcount=1 才入队
   countdown 0）——入队再失败也计入，坏 broker 下每行至多 3 次自愈
   后转手动重投（既有兜底不变）。任务体认领后 attempt_count≥1，行
   自然离开目标集。与 WP1 清扫同一 celery 任务 / lifespan 周期。

### WP4 投递健康视图

10. **服务** `delivery_health`（read guard，非归属 404 不泄漏存在性）：
    每订阅——`success_rate`（最近 20 条窗口内 success 占比；无投递
    **None 不虚构 100%**）、`last_failure_reason`（最近一条 failed 的
    原因码）、`stuck_delivering`（超租约的 delivering 行数——与清扫器
    同源判定）、`next_retry_at`（非空 next_attempt_at 最早值）。只读
    不 commit；投影无 secret_digest。
11. **端点** `GET /projects/{id}/notification-deliveries/health`
    （notification_subscriptions.py——ADR-0356 投递面的自然家；第一版
    即 `get_current_user` Depends，PUBLIC_MUTATING_ALLOWLIST 零新增；
    GET 读面不经 allowlist 机制）。
12. **面板**：通知面板新增「投递健康」区（`DeliveryHealthPanel`，挂
    SubscriptionPanel 尾部）：每订阅一行——原生 SVG 双 rect 条形
    （成功率，`role="img"` + aria-label 含百分比；≥99.9% 成功色）、
    最近失败原因码、滞留徽标（>0 才渲染）、下次重试时间。**按需加载**
    （load 按钮，与订阅清单同款交互——不自动请求，j92 无 stub 不受
    扰）；全原生控件键盘可达；i18n `workflowSchedule.notifications.health.*`
    14 静态键（ADR-0330 棘轮：禁拼接；zh-CN/en-US 同键集纯新增）。

### WP5 签名固定向量 + 独立校验示例

13. 用户指南新增「固定测试向量」：SECRET / `t=1797724800`（2026-12-20
    T00:00:00Z）/ BODY / 期望 `v1` / 期望头原样——向量值由**独立
    stdlib 实现**生成（非仓库代码）。指南同步给出**独立校验示例**
    （只 `import hashlib,hmac`，与仓库实现零关联；含篡改反例断言）。
    测试双侧钉扎：仓库 `verify_signature_reference` 对向量通过 +
    **指南代码块被测试提取并 exec 运行**对同一向量通过（文档即用例，
    照文档实现即可校验）；另钉篡改失效、±300s 时间窗边界（299 过 /
    301 拒）、头解析。

## Consequences

- **测试实证**：workflow_runtime 新增 55 例（在途恢复与竞态 14——含
  「发送途中另一连接可见持久租约」的真·两连接钉扎 / 载荷与匹配 14 /
  健康聚合与路由 11 / 签名向量 6 / 入队自愈 10——含端到端「入队失败
  零人工完成投递，尝试次数恰 1」）；前端 vitest 新增 13 例
  （DeliveryHealthPanel）。出站用例全部注入桩，零外网。
- **迁移**：0128 单列 additive（server_default="0" 与模型字面一致）；
  无 Boolean 列（无整数字面量问题）；alembic heads 恰 1（0127_python_
  workbench_v4 链尾顺延——见 WP3 条目 8 的重编说明）。
- **诚实边界**：
  - 清扫与慢发送的真长尾（>120s 的在途——超出 5s+10s 超时的异常
    情形）仍可能双发——at-least-once 语义的诚实上限不变，接收方按
    稳定 delivery id 去重；
  - 竞态用例是共享缓存 SQLite 上的顺序状态模拟 + 两连接可见性钉扎，
    未在 PG READ COMMITTED 下实证并发锁等待；生产语义由条件 UPDATE
    的 WHERE 复核（EPQ）与行锁给出（ADR 声明以代码语义为准）；
  - broker 长 outage 下自愈预算会在 ~3 分钟内烧尽（60s 窗 × 3 轮），
    恢复后这些行 `self_heal_count=3` 不再自动补队——瞬断换永久降级
    的代价是有界性的对价，此刻转手动重投（冷却窗留待需要时另案）；
  - 清扫器入队失败后行账在 retrying、清扫不二投——真实兜底为手动
    重投（行内注释已如实）。
- **词表**：reason 词表 +`lease_expired`；payload 键集三表（SLA 8 /
  预算 9 / 模板 10）测试钉住；i18n health 键集 zh/en 一致。

## Out of Scope

- 跨组织订阅；短信 / IM 专用适配；邮件渠道（登记未实现不变）。
- 出站策略修改（egress/SSRF 只读消费；签名、握手、目标地址校验不放宽）。
- 预算 / SLA / 模板共享语义（只改事件记录处载荷）。
- 重试链入队失败行（retrying 有 next_attempt_at 账面）的自动自愈——
  手动重投兜底不变（WP3 明确只覆盖首发无尝试行）。
