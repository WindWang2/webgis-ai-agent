# P7 DECISIONS — 关键决策与理由

## D1 两新表而非复用 0115 webhook 表
0115 `workflow_webhook_hooks/deliveries` 是**入站触发钩**语义（外部签名事件→本仓触发工作流），
与本波出站订阅（本仓事件→外部接收方）方向相反、生命周期与守卫语义不同。混用将迫使入站表承载
出站字段（握手状态/过滤矩阵/退避账本），污染两个域。决策：另立 `workflow_notification_subscriptions`/
`workflow_notification_deliveries`，签名配方镜像入站（生态一致性）但表独立。

## D2 celery 链式 countdown 退避，不依赖周期扫描
仓内无 beat 常驻——schedule tick 系「外部 beat/运维显式触发」（BASELINE 实测）。若投递依赖周期
扫描，无 beat 部署中重试永不发生。决策：首次投递 countdown=5s 直入队，重试以任务体内
`apply_async(countdown=30*4^(n-1))` 链式自举——链即调度。代价：worker crash 断链（残余风险已披露，
手动重投兜底）。

## D3 fanout 乘产生方事务（SAVEPOINT 旁路）而非独立扫描
投递行必须与通知行同事务可见，否则计数窗口与操作者感知割裂。`record_notification` 已有 SAVEPOINT
旁路纪律，fanout 同为旁路分支（双保险 try——失败绝不炸通知主路径）。冲突（跨事务幂等撞上）时
expunge 硬防滞留污染产生方 commit。

## D4 密钥 SHA-256 digest 落库，明文仅创建/轮换回吐一次
镜像 0115 入站钩纪律（ADR 交叉引用）。HMAC 密钥在数学上只需双方持有相同字节——digest 落库意味着
仓库存储泄露不直接泄露签名能力。代价：轮换必须回吐明文（R11 根治的缺陷——初版静默丢弃即死密钥）。

## D5 握手硬门控：2xx+回显 challenge 才 verified，未过硬禁启用
spec 明列「验证通过才启用」。url 变更/密钥轮换强制重握手——目标易手或密钥易手后旧验证不再有效。
email_digest 渠道无握手语义（登记未实现，渠道闸先行拒绝，握手不歧义）。

## D6 形状检查恒执行，注入点只管网络策略
slice A 红测试暴露：初版 `validate_url_fn` 注入点旁路了**全部**校验包括形状检查——测试桩环境漏检
畸形地址。重构：绝对 http/https 形状检查无条件执行在注入点之前，注入只替换网络策略面
（egress+SSRF）。生产链 `validate_target_url` = 形状 + `assert_egress_allowed` + `DataFabricSecurity.validate_url(allow_private=False)`。

## D7 幂等锚 = 唯一索引而非预查
`(subscription_id, notification_id)` 唯一索引 `uq_wfnotifdel_sub_notification` 为单一事实源。
预查-再插入存在 TOCTOU 窗口；唯一索引把并发竞态转化为确定性冲突，配合 SAVEPOINT+expunge 旁路。
投递行 FK CASCADE 随订阅灭——账本不悬置（documented tradeoff：删除订阅即失投递史）。

## D8 原子认领 UPDATE 一统并发面（review 清偿）
`deliver_one` 入口 `UPDATE … SET status='sending' WHERE id=? AND status IN ('pending','retrying')`——
0 行即 skipped。单点清偿三个 P1：分叉链双发（P1-4）、delivering/retrying 行重投（P1-1）、
broker 重投重复执行。数据库行锁即真相，无应用层锁表。

## D9 双码渠道拒绝：CHANNEL_INVALID vs CHANNEL_NOT_IMPLEMENTED
词表外（sms/空串/大写/None）= INVALID；词表内但未实现（email_digest）= NOT_IMPLEMENTED。
语义精度让客户端可区分「永不支持」与「等待落地」——email 渠道未来实现时客户端零迁移。

## D10 task_queue.py include 追加一字符串（最小触碰）
投递任务须被 worker 发现；task_queue.py 非禁改面（核查过 P1-P6 占用清单），include 列表追加模块名
为最小语义触碰。不新建调度器、不改既有任务。

## D11 严重程度过滤消费 payload_json
notifications 表无 severity 列（BASELINE 实测）——过滤器从 `payload_json.severity` 读取，
无键事件视为不匹配任何 severity 过滤（workflow_id 同理：sla 载荷有键、budget/template 无键——
workflow 维度订阅对无键事件不匹配，spec 语义已文档化于 ADR/指南）。

## D12 响应体 64KB 流式上限自建
`bounded_get` 只覆盖 GET（BASELINE 实测）——POST 投递用 `make_safe_session` 流式读取手动限额，
每跳 redirect 重过闸由 make_safe_session 保证。超时连接 5s/读取 10s。
