# P7 PLAN — 八工作包排序与依赖

## 设计定型（DECISIONS.md 详录）
- 两新表：`workflow_notification_subscriptions` + `workflow_notification_deliveries`（迁移 0124 单文件建两表，0115 范式）
- severity：静态 per-type 映射（sla_breached=critical，budget_threshold=warning，recovered/template=info）——不动通知表语义
- 投递：fanout 同事务写 delivery 行 → celery 链（countdown 首发 5s 吸收提交窗口 + 行缺席自愈重试 ≤1min + 失败指数退避 countdown 重投）——无新调度器
- 幂等锚：deliveries UNIQUE(subscription_id, notification_id)
- 握手：创建/修改同步带挑战 POST，2xx+回显 challenge 才 verified；enabled∧verified 才生效
- 签名：镜像入站（t=ts,v1=hmac 头、sha256(secret) 为钥、ts.body 消息）；提供接收方参照验签函数
- 邮件：无基建 → email_digest 渠道 API 拒收 CHANNEL_NOT_IMPLEMENTED + UI 诚实说明

## 工作包顺序
1. WP1 迁移领号+两表+模型+订阅服务层（CRUD/守卫/上限） → 红先行测试
2. WP2 签名模块+出站投递器（安全会话/超时/限额）+握手 → 桩服务测试
3. WP3 投递状态机+退避+手动重投+幂等 → 桩服务测试
4. WP4 email_digest 拒收登记（轻量，并入 WP1 渠道词表）
5. WP5 路由面（订阅 CRUD/交付历史/重投）+auth-enforcing
6. WP6 前端订阅管理面板+文案+vitest
7. WP7 旅程 j92+registry 1 行
8. WP8 ADR-0356+指南+词表+CONTEXT → review → PR
