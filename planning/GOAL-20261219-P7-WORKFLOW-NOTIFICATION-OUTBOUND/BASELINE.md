# P7 BASELINE — 工作流通知的出站渠道

- 基线：origin/master `d8cd41025`（2026-12-19 实测头部，与 prompt 一致）
- 分支：`zcode/p7-workflow-notification-outbound-20261219-d8cd4102`（独立 worktree `../wt-20261219-p7`）
- 开放 PR：#2478（qa-open-api-batch2，与 P7 无占用面交叠）；issues 0
- ADR 最大 0353（P5/P6 用 0354/0355）→ 本波 **0356**；旅程最大 j90（P5 用 j91）→ 本波 **j92**；迁移最大 **0123** → 本波领 **0124**
- P4 出站策略 PR 未开放 → 出站策略按 master 现状只读消费；内网接收方限制在 ADR/指南如实说明

## 现状实测（开局三读+双侦察）
- 通知：`record_notification` 旁路 SAVEPOINT 永不 raise；type 词表 4 态（budget_threshold_exceeded/sla_breached/sla_recovered/template_version_available）；**无 severity 列**（payload_json 唯一自由面）
- 三产生点：budgets.py:408 `_emit_budget_notifications` / sla.py:284 `evaluate_slas_for_run` / template_subscriptions.py:226 `fire_version_available`（挂点 template_sharing/template_market）
- 路由范式：`Depends(get_db)+Depends(get_current_user)+actor_ids`；归属守卫下沉服务层 `ProjectService.get_project_with_auth`（读）/`get_project_for_write`（写）；typed error→404/422 detail={code,reason}
- **既有 webhooks.py = 入站触发钩**（HMAC 验签外部→本仓），0115 已建 workflow_webhook_hooks/deliveries——语义不同，本波出站订阅+投递另立新表；签名格式镜像入站（t=,v1= 头、sha256(secret) 为 HMAC key、ts.body 消息、300s 窗）保持生态一致
- 出站策略两层：`app/core/egress.py` egress_allowed/assert_egress_allowed（allowlist 部署层）+ `DataFabricSecurity.validate_url`（SSRF 私网/元数据拒绝含 DNS）；受控会话 `make_safe_session`（每跳 redirect 过门）；**bounded_get 只覆盖 GET**——POST 需自建流式限额
- **邮件能力：无**（smtplib 在禁用 import 黑名单）→ WP4 如实登记未实现
- **仓内无 beat**：schedule tick 系「外部 beat/运维显式触发」→ 投递不依赖周期扫描，用 celery 链式 countdown 退避
- 迁移协议：分支需先在 .alloc.json segments 登记段位再领号；Boolean 列 `server_default=sa.true()`；0115 为建表范式（幂等 _table_exists 守卫）
- 前端：NotificationList.tsx 静态键映射（ADR-0330 禁拼接）；governance.ts 非本波占用面→新 API 客户端协位于 notifications/ 目录内
