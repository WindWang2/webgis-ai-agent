# ADR-0356：工作流通知的出站渠道——订阅规则 / 带签名的 Webhook 出站 / 投递记录与重试 / 通知面板的订阅管理

**Date:** 2026-12-19
**Status:** 已实现
**Branch:** `zcode/p7-workflow-notification-outbound-20261219-d8cd4102`
**Baselines:** ADR-0341（通知事件总线——应用内清单，本 ADR 补出站腿）· ADR-0331（持久作业/调度语义）· ADR-0202（出站策略 egress）· origin/master `d8cd41025`

## Context

ADR-0341 建立的通知事件总线只有应用内清单（轮询读面）：事件（预算阈值 /
SLA 违约与恢复 / 模板新版本）落库后只能在界面里查看，其「外部告警渠道
集成」被明确列在范围之外。运维与集成场景需要事件**主动送达**——项目
方把通知推到自己的 Webhook 接收端（告警平台、IM 桥、自动化网关）。

既有可复用面决定了本 ADR 的形状：

1. **入站 webhook 已存在**（迁移 0115 `webhooks.py`）：HMAC 触发钩，
   token/secret 以 SHA-256 digest 落库、明文仅创建时回吐一次；签名配方
   `signature_message(ts, body) = ts + "." + body`、头格式
   `t=<epoch>,v1=<hex>`、`hmac.compare_digest` 校验。出站镜像此配方——
   同一套签名校验心智，入站出站共用一份参考实现文档。
2. **出站策略统一闸门**（ADR-0202 `app/core/egress.py` +
   `data_fabric/security.py`）：SSRF 私网/元数据拒绝 + 部署级 egress
   策略。12-18 的 SSRF 修复（#2470/#2471）确立了「调用方可控地址必须
   过闸」的红线——Webhook 目标地址正是调用方可控地址。
3. **无仓内 beat 调度器**：celery 自身 countdown/eta 重投即调度
   （`schedule_tasks.py` 的持久作业先例）；不新建调度器是任务书边界。
4. **无邮件发送基建**：仓库无 SMTP/sendmail 配置与实现
   （`rg -i "smtp|send_mail|sendmail" app/` 仅命中安全词表提及）。

## Decision

### WP1 订阅规则（迁移 0124）

1. **`workflow_notification_subscriptions` 表**：项目级订阅规则——
   `project_id` × 可选 `workflow_id` 过滤 × `event_types`/`severities`
   JSON 词表过滤（空集 = 全部）× `channel` 词表 CHECK
   {webhook, email_digest} × `target_url` × `secret_digest`（SHA-256，
   明文创建时回吐一次后永不可再得——0115 同款纪律）× `enabled` ×
   `handshake_state` CHECK {pending, verified, failed}。
   每项目上限 20 条（`MAX_SUBSCRIPTIONS_PER_PROJECT`）。
2. **匹配矩阵**（`_matches`）：`enabled ∧ verified ∧ channel=webhook`
   之外，类型/严重程度/工作流三维过滤；严重程度为事件类型的静态推导
   （sla_breached=critical、budget_threshold_exceeded=warning、其余
   info——推导表集中登记，缺省 info）。
3. **归属守卫**：读面/写面分离转发 `ProjectService` 权威解析——非归属
   一律 404 不泄漏存在性；跨项目 id 访问同样 404。

### WP2 带签名的 Webhook 出站

4. **签名配方**（镜像入站，接收方可独立校验）：
   `signature_message(ts, body) = ts.encode() + b"." + body`；HMAC 键 =
   `bytes.fromhex(secret_sha256_hex)`；头 `X-WebGIS-Signature:
   t=<epoch>,v1=<hex>`；另带 `X-WebGIS-Event-Id`（通知 id）与
   `X-WebGIS-Delivery-Id`（投递 id）事件标识。接收方校验纪律：
   `hmac.compare_digest` + 时间戳容差（参考实现
   `verify_signature_reference` 默认 ±300s，过期即无效）。
5. **握手门控**：创建或修改（url/密钥变更，或从未 verified 启用请求）
   先发挑战握手——POST `{"type":"workflow_notification_handshake",
   "challenge":"<hex>"}`，**2xx 且回显 challenge** 才置 verified；
   未过即 `failed` 且强制 `enabled=False`（spec 硬约束：握手未通过
   不启用）。行仍落账（可修复后重试启用——启动作即触发重握手）。
6. **形状/策略 split**：URL 形状检查（绝对 http/https）**恒执行不经
   注入点**；网络策略（egress + SSRF）走 `validate_target_url` 生产链
   ——`assert_egress_allowed(dependency_id="workflow-notification-webhook")`
   先行，`DataFabricSecurity.validate_url(allow_private=False)` 继后
   （私网/环回/链路本地/云元数据/IPv6 ULA 全拒）。本 ADR **只消费**
   出站策略，不改策略文件；内网接收方需等 P4 的受信私网配置出口落地
   （文档如实说明）。
7. **传输约束**：连接超时 5s / 读取超时 10s（握手 5s）；响应体逐块
   上限 64KB；`make_safe_session(allow_private=False)` 每跳 redirect
   重过 SSRF+egress 闸（防 redirect 逃逸——与 data_fabric 同门）。

### WP3 投递记录与重试

8. **`workflow_notification_deliveries` 表**：投递账本——`subscription_id`
   FK CASCADE × `notification_id` × `project_id` 反规范化 ×
   `status` CHECK {pending, delivering, success, retrying, failed} ×
   `attempt_count` × `last_reason_code`（ok / http_error / timeout /
   connection_error / disabled / row_missing / url_rejected）×
   `last_http_status` × `last_error`(≤500) × `next_attempt_at` ×
   `delivered_at`。**幂等锚 = `(subscription_id, notification_id)`
   唯一索引**——同一事件对同一订阅至多一条投递行，fanout 重入/重放
   零重复（唯一索引即物理防线，存在性检查只是快路径）。
9. **扇出同事务**：`record_notification` 在自身 SAVEPOINT 旁路内追加
   `fanout_notification`——订阅匹配 → 投递行同库同事务落账 → celery
   `apply_async(countdown=5s)` 首发（countdown 覆盖事务提交窗口）。
   双保险纪律：扇出失败绝不炸通知主路径（与通知旁路自身同级
   try/except）。
10. **链式退避**（仓内无 beat——celery countdown 自我重投即调度，
    不新建调度器）：失败后 `30s × 4^(n-1)` 退避（30s/2m/8m/32m），
    上限 5 次尝试；超过即 `failed` 终态停止。celery 任务体
    `workflow_notification_deliver` 委托 `deliver_one` 状态机——
    **行缺席有界自愈**（事务提交窗口 vs 事务回滚不可分辨：固定 5s ×
    至多 12 次 = 60s 预算，耗尽自然终止，绝不虚构投递）；终态行
    skipped（链式绝不重复投递）；订阅禁用/失验证/删除 → failed(disabled)
    不发请求。
11. **手动重投——append-only 账本**（数据完整性复审清偿，取代初版
    「原地重置」错误设计）：`redeliver_delivery`（写面守卫）以被点击
    行定位 (subscription, notification) 对，取最大 `chain_seq` 为当前
    链——**新行落账**（chain_seq+1 / pending / attempt 0），commit 后
    countdown=0 入队，响应即新行。前行历史**绝不改写**（审计铁律：
    初版原地重置把 attempt_count/last_reason/last_error 清零——重投
    即毁证，且唯一索引 `(sub, notification)` 使 spec 验收「记录新增
    一条」在真实后端根本不可能成立——mock 旅程假绿掩盖了违反）。
    当前链行非终态时**原子取代**为 `superseded` 终态（其 countdown
    链任务迟到即 skipped——认领门天然排除终态，链隔离不靠默契）；
    新鲜在途行（delivering ∧ updated_at 未超 `STUCK_DELIVERING_S`）
    typed `DELIVERY_IN_FLIGHT` 拒投（防与在途发送并行双发）；超龄
    delivering（staleness 进 WHERE 竞态安全）视为 worker 崩溃卡死——
    重投是其**唯一恢复路径**。唯一索引改为
    `(subscription_id, notification_id, chain_seq)`——fanout 恒写
    chain 0 即幂等锚不受损，链增长合法。
12. **密钥轮换回吐**：`rotate_secret` 必须回吐新明文（仅此一次）——
    否则接收方永远无法校验，轮换即死密钥（服务层测试钉扎）。
13. **并发认领语义**（独立 review 清偿）：`deliver_one` 入口为原子
    `UPDATE … SET status='delivering', attempt_count=attempt_count+1
    WHERE status IN ('pending','retrying')`——并发 worker / redeliver
    分叉 / broker 重投下的第二执行者 rowcount=0 → skipped，**任一时刻
    每条投递行至多一个在途发送**。（初版分析「手动重投因此全状态
    安全：旧链任务与新链任务先到先得，败者 skipped」经完整性复审
    证伪——失败路径下行归 retrying 而认领门恰含 retrying，旧链
    countdown 任务照样认领成功，两链交错发货、退避节奏全毁；
    append-only 重设计后链即行、行终态即链死，此干扰结构性消除。）
    接收方侧去重由稳定的
    `X-WebGIS-Delivery-Id`（行 id 跨重试不变）支持——at-least-once
    语义下 HTTP 级恰好一次不可达，这是诚实上限。手动重投的入队严格
    在 commit 之后（否则快 worker 读旧终态 skipped 永久空转）；入队
    参数取 commit 前捕获的行 id（commit 后 ORM 对象 expired，属性
    访问触发 refresh 重启事务）。fanout 唯一冲突路径 expunge 硬防
    （本版 SQLAlchemy 实证冲突对象不滞留 session，但该行为版本敏感
    ——显式逐出钉死「绝不污染产生方 commit」）。

### WP4 邮件渠道——如实登记未实现

13. 仓库无邮件发送配置与实现（实证：`rg -i "smtp|send_mail|sendmail"
    app/` 仅命中安全词表）。`email_digest` 登记在 channel 词表但
    `create` 即 typed 拒收 `CHANNEL_NOT_IMPLEMENTED`（**不静默降级、
    不引入新依赖**）；界面与文档如实说明。投递面 `_matches` 的
    channel=webhook 闸为纵深防御（即使行被强行启用也不进扇出）。

### WP5-WP6 前端与旅程

14. **订阅管理面板**（`SubscriptionPanel`，挂 MetricsPanel 通知段，
    零新依赖）：创建（URL + 事件类型/严重程度多选，原生控件键盘可达）
    /启停/删除/轮换密钥 + 明文密钥一次显示（含「仅显示一次」警示）
    + 投递历史展开（状态/原因码/尝试次数）+ 终态行手动重投按钮 +
    aria-live 播报 + email_digest 未实现如实说明。视图投影绝不渲染
    digest。i18n 静态键映射（ADR-0330 棘轮），zh-CN/en-US 同键集
    （workflowSchedule.notifications.subscriptions 只增键）。
15. **旅程 j92**（mock 档 smoke）：新建订阅握手通过（密钥一次显示 +
    已验证/已启用入行）→ 预算阈值事件投递 success → 手动重投记录
    新增一条；registry.ts 末尾恰 +1 行。

## Consequences

- **commit 纪律分层**：路由直面服务（CRUD/redeliver）服务尾 commit
  （schedules.py 同款）；`fanout` 乘产生方事务不 commit；`deliver_one`
  flush-only 由 celery 任务体 commit。三层各有唯一属主，绝不混用。
- **形状/策略 split 的测试缝**：单测注入 `url_validator` 只管网络
  策略段，形状检查恒执行——注入不能绕过形状防线（WP1 测试暴露并
  钉扎的注入旁路缺陷，已根治）。
- **幂等的纵深**：唯一索引是物理锚；fanout 存在性检查是快路径；
  deliver_one 终态 skipped 是链式防线。三层独立，任何单层失效不
  致重复投递。
- **测试实证**：workflow_runtime 新增 82 例（订阅规则与守卫 20+ /
  签名与握手 15 / 投递与重试与幂等 22 / 出站策略校验 8 / 渠道边界 9 /
  路由矩阵 19），目录累计 790+；前端 vitest 新增 12 例
  （SubscriptionPanel）。出站用例全部字面 IP/桩服务，零外网零 DNS。
- **迁移**：0124 两新表 additive；Boolean 列 `server_default=sa.true()`
  构造参数（无整数字面量）；水位线单头 0124；SQLite 在线实证链
  0001→0124 全序执行 + 模型零漂移（本机无 docker/PostGIS——PostGIS
  实证依赖 CI 迁移门，如实披露）。
- **新端点全部 auth-enforcing**：`get_current_user` Depends 第一版
  即在，PUBLIC_MUTATING_ALLOWLIST 零新增（tests/test_api_auth_required
  42/42）。

## Out of Scope

- 跨组织订阅；短信与即时通讯的专用适配；邮件渠道实现（登记未实现）。
- 出站策略文件修改（`app/core/network.py`/`data_fabric/security.py`
  只读消费）；受信私网配置出口（P4 面）。
- WebSocket/SSE 实时推送面——出站为 webhook 单渠道。
- 投递载荷的跨版本 schema 治理（payload = 通知行 payload_json 引用式
  投影 + 事件标识头，版本化待消费方生态成熟后另案）。

## 数据完整性复审补记（2026-12-19 深夜，用户驱动）

四项缺陷与清偿（全部严格 TDD 红先行，迁移 0124 未合并故原地修正）：

1. **F1 审计抹除+spec 违反**（P1）：初版原地重置与唯一索引使「记录
   新增一条」永不可能且毁证——清偿为 append-only 链设计（条目 11）。
2. **F2 链干扰**（P1）：retrying 行被多链交错认领——链即行+superseded
   终态结构性消除，`test_integrity_redeliver_supersedes_retrying_row_chain_isolated`
   钉扎（旧链迟到任务 skipped 零发送）。
3. **F3 在途双发窗+卡死无恢复**（P1）：初版 redeliver 无条件重置连
   在途行都覆盖（countdown 0 即并行双发）；新鲜在途拒投+超龄卡死
   恢复双测试钉扎。
4. **F4 SQLite FK 沉睡**（实证）：无 pragma 的 SQLite 静默不强制外键
   ——CASCADE 语义从未被真测（`test_delete_subscription` 空绿）。
   pragma 引擎级联实证测试在案；附带发现：pragma 一开全表 FK 皆醒，
   测试数据须先有 organizations 行方有尊严——仓内全量 SQLite 测试
   基建的沉睡约束在此首次显形。
