# BASELINE — P5 工作流通知投递强化（2026-12-20 夜）

- 基线：origin/master `345d3c4aa`（实测头部一致；worktree `../wt-20261220-p5`）
- 开放 PR：#2487(P1)/#2488(P2)/#2489(P3)——占用面与本目标边界表一致；开放 issue：0
- ADR 最大编号 0356（本波用 0359；P3 用 0357、P4 用 0358）
- 旅程最大编号 j92（本波用 j93）
- alembic 单头 `0126_python_workbench_v3`（文件图实测恰 1 头；本波如需新列领 0127）

## 上一波（ADR-0356，PR #2482）如实披露的三个残余（PR_BODY 原文）

1. worker crash 于在途发送后行滞留 delivering——手动重投可复活（at-least-once 诚实上限；接收方以 X-WebGIS-Delivery-Id 去重）
2. workflow 维度过滤依赖载荷 `workflow_id` 键——SLA 载荷有、预算/模板载荷无：workflow 维度订阅对无键事件不匹配
3. 入队失败残余=行在账无任务（手动重投兜底，账实一致）

## 关键代码事实（已亲读）

- `app/services/workflow_runtime/notification_delivery.py`（925 行）：
  - 认领门 `deliver_one:678-694`：原子 `UPDATE SET status='delivering', attempt_count+1 WHERE status IN ('pending','retrying')`，rowcount=0 → skipped
  - 回写 `:747-781`：success/retry/failed 均为 ORM 属性集（无条件按主键写）
  - `_enqueue_celery:567-576` 与 `fanout_notification:629-632`：入队失败吞异常（行在账无任务）
  - `redeliver_delivery:806-892`：append-only 链；新鲜在途（delivering ∧ updated_at 未超 `STUCK_DELIVERING_S=120`）typed 拒投；超龄 delivering 原子取代 superseded（staleness 进 WHERE）
  - celery 任务体 `workflow_notification_deliver:900-924`：行缺席自愈 5s×12
  - 常量：MAX_ATTEMPTS=5、BACKOFF 30s×4、FIRST_ATTEMPT_COUNTDOWN_S=5
- 路由 `app/api/routes/notification_subscriptions.py`（331 行）：订阅 CRUD + deliveries + redeliver，全部 `get_current_user` Depends；`workflow_notifications.py`（ADR-0341 面板清单+已读）
- 前端：`components/workflow/notifications/{SubscriptionPanel,NotificationList}.tsx`；client `lib/workflow/governance.ts:284-424`；i18n `workflowSchedule.notifications.subscriptions` 33 键（zh-CN）
- j92 旅程：`frontend/e2e/journeys/j92-notification-subscription-delivery.journey.ts`（mock 档有状态内联 stub）
- registry.ts 尾行 j92（本波 j93 追加其后）
