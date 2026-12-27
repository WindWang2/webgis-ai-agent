# BASELINE — P4 工作流通知渠道扩展（2026-12-22 波）

- 基线：origin/master `5b4e8b45b`（2026-12-22，PR #2500 merge）。开局实测 `git log origin/master --first-parent -1` = `5b4e8b45b`，与任务口径一致，无需重核。
- worktree：`../wt-20261222-p4`，分支 `zcode/p4-notification-channels-im-email-20261222-5b4e8b45`。
- 开放 PR（开局读）：9 个 —— PR 2502（p2 同波分支 `zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45`）、PR 2501（p3 同波分支 `zcode/p3-storymap-tour-editor-20261222-5b4e8b45`）+ 7 个 dependabot 依赖更新。同波合并模拟对象恰为 p2/p3 两个分支。
- 环境安装：frontend `pnpm install --frozen-lockfile` 完成；后端 `.venv` + `requirements-dev.txt -c requirements.lock` 完成。
- 现状事实（与任务「已核对事实」一致）：
  - `SUBSCRIPTION_CHANNELS = (webhook, email_digest)`；`_validate_channel` 对 email_digest 返回 `CHANNEL_NOT_IMPLEMENTED`。
  - 订阅表无按渠道配置列；投递表已有 self_heal_count（0128）。
  - 自愈现状：`requeue_unattempted_deliveries` 只覆盖 `pending ∧ attempt_count=0`（首发无尝试）；`retrying ∧ 已过 next_attempt_at` 的行入队失败只能手动重投。
  - 发送路径：`http_post_signed` → `make_safe_session(allow_private=False)`；异常分类 timeout/connection。
  - 既有测试：test_v6_notification_outbound.py 74 例、test_v6_notifications.py 9、test_v6_notification_subscription_routes.py 24、test_v7_notification_delivery_health.py 11、test_v7_notification_delivery_recovery.py 24、test_v7_notification_payload_workflow_id.py 14。
  - 前端：`frontend/components/workflow/notifications/{SubscriptionPanel,DeliveryHealthPanel,NotificationList}.tsx` + 3 个测试；wire 类型在 `frontend/lib/workflow/governance.ts`；i18n `frontend/messages/{zh-CN,en-US}/workflowSchedule.json` 的 `notifications.subscriptions` 段。
  - conftest `_ENV_BASELINE` setdefault 钉扎模式（tests/conftest.py ~L255）。
  - 迁移链单头：max `0128_notification_delivery_self_heal`；ownership.json `migration_watermark=128`。
