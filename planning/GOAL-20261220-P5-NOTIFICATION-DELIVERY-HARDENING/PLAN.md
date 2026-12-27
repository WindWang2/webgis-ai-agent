# PLAN — P5 工作流通知投递强化

目标：修掉 ADR-0356 三个残余 + 投递可观测性 + 签名向量，七个 WP 顺序完成。

## WP1 在途发送的恢复（租约 + 清扫器）

- 复用 `updated_at` 作为租约时间戳（认领即刷新），租约时长 = 既有 `STUCK_DELIVERING_S=120`（> 连接 5s + 读取 10s 超时上限，双份余量）。**不加列**（无迁移负担；与 redeliver 的超龄判定同源）。
- 新服务函数 `sweep_stuck_deliveries(db, *, now=None, enqueue=None, lease_s=STUCK_DELIVERING_S, limit=...)`：
  - 目标：`status='delivering' ∧ updated_at < now-lease`（staleness 进 WHERE——与 redeliver :857-869 同款竞态安全）；
  - 动作：条件 UPDATE → `status='retrying'`、`last_reason_code='lease_expired'`（新词表常量）、`next_attempt_at=now`、`updated_at=now`；rowcount=1 才 `enqueue(id, 0)`；
  - 「结果未知」语义：不改写任何已有结果字段（last_error/http_status 原样保留），仅转移状态让既有链重投——真实回写（ORM 按 PK 写）落在清扫转移之后仍会生效；落在之前则清扫 WHERE 不命中，零覆盖。
  - 词表：模型加 `REASON_LEASE_EXPIRED="lease_expired"`（String 列无 CHECK，纯常量扩词表）。
- deliver_one 回写改为条件 UPDATE（`WHERE id ∧ status='delivering'`）：任何写手只在「本行仍在途」时落结果——清扫器的中间转移与迟到任务都覆盖不了终态（竞态用例钉扎两种交错）。
- 生产接线：celery 任务 `workflow_notification_delivery_sweep`（外部 cron 可触发；仓内无 beat 纪律不变）+ main.py lifespan 周期任务（镜像 `_periodic_stale_job_sweep` :736-770 与 recovery 先例；env 间隔）。

## WP2 按工作流维度的可靠匹配（载荷补齐 workflow_id）

- SLA：不动（`sla.py:334-347` 载荷已带 workflow_id；键集钉住测试）。
- 预算：`budgets.py:_emit_budget_notifications` 批量回查 `WorkflowBudget.workflow_id`（事件行无该列），payload 增加 `workflow_id`（预算行所属工作流；project 口径 = None）。
- 模板：`template_subscriptions.py:fire_version_available` payload 增加 `workflow_id`（domain=workflow 时 = source_template_id，即 Workflow 行 id；其余域 = None）+ `workflow_id_reason`（`template_workflow_bound` / `template_not_workflow_bound`）。
- 匹配行为：SLA 不变；预算事件由「无键不匹配」纠错为「按其工作流匹配」——写入 ADR-0359（纠错而非扩张）。
- 三类事件键集用测试钉住（精确键集断言）。

## WP3 入队失败自愈

- 迁移 0127：`workflow_notification_deliveries` 加 `self_heal_count` Integer NOT NULL server_default '0'（有界自愈的持久计数；编号顺延单头 0126）。
- 新服务函数 `requeue_unattempted_deliveries(db, *, now=None, enqueue=None, wait_s=SELF_HEAL_WAIT_S=60, max_per_row=SELF_HEAL_MAX_PER_ROW=3, limit=16)`：
  - 目标：`status='pending' ∧ attempt_count=0 ∧ created_at < now-wait_s ∧ self_heal_count < max`；
  - 动作：先条件 UPDATE `self_heal_count+1`（预算先扣——入队再失败也计入，杜绝无限循环），rowcount=1 才 enqueue(id, 0)；
  - 既有任务体认领后 attempt_count≥1，行自然离开目标集；入队成功但 worker 反复崩才需要第二次自愈——上限 3 次后转手动重投。
- 测试：入队失败注入（fanout enqueue raise）→ 自愈扫描一次 → 投递成功零人工（贴尝试次数）。

## WP4 投递健康视图

- 服务 `delivery_health(db, *, project_id, user_id, org_id, window=20)`（read guard）：每订阅 {success_rate（最近 N 条成功率）、last_failure_reason（最近一条 failed 的原因码）、stuck_delivering（超租约未更新的 delivering 行数）、next_retry_at（非终态行最近 next_attempt_at）}。
- 路由：`GET /projects/{project_id}/notification-deliveries/health`（notification_subscriptions.py；get_current_user + read guard；schema 内联同文件）。
- 前端：`components/workflow/notifications/DeliveryHealthPanel.tsx`——每订阅一行：原生 SVG 条形（成功率，role=img + aria-label）、失败原因码、滞留标记、下次重试时间；governance.ts 加 `fetchDeliveryHealth`；i18n workflowSchedule.notifications.health.*（zh/en 同键集）；键盘可达（原生元素、无拼接键）。

## WP5 签名向量 + 独立校验示例

- 固定向量：secret / timestamp / body / 期望 `X-WebGIS-Signature` 头（测试常量 + 文档表格）。
- 测试：① 仓库 `verify_signature_reference` 对向量通过；② 篡改 body → false；③ 过期时间戳 → false；④ 从用户指南提取独立代码块 exec 运行（与仓库实现零 import）对同一向量通过。
- 文档：`docs/user-guide/workflow-notification-outbound.md` 增「固定测试向量」节 + 独立 Python 校验示例（只 import hashlib/hmac，接收方可直接复制运行）。

## WP6 旅程 j93

- `frontend/e2e/journeys/j93-notification-delivery-health.journey.ts`（mock 档 smoke）：新建订阅握手 → 预算阈值事件按工作流匹配投递 → 健康区显示成功率 → 模拟失败出现原因码 + 下次重试时间。registry.ts 末尾追加 1 行。j92、j89 原样不动。

## WP7 测试与文档

- 后端（新增 ≥38）：recovery ≥10、payload/matching ≥10、self-heal ≥8、health ≥6、签名向量 ≥4。
- 前端 vitest ≥10（DeliveryHealthPanel + governance wire）。
- ADR-0359；用户指南（健康区 + 自愈 + 清扫 + 向量）；CONTEXT.md 叙事段；reason 词表扩展记录。

## 顺序

R1-R3 WP1 → R4-R5 WP2 → R6-R7 WP3 → R8-R10 WP4 后端+前端 → R11 WP5 → R12 j93 → R13 文档/ADR → R14 全量校验 → R15 review + PR。节流纪律：中间只跑定向 pytest/vitest 单文件。
