# LEDGER — P4 通知渠道扩展

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

第1轮 | worktree + 开局三读 + 2 只读 subagent（投递审计 / 平台文档）| origin/master=5b4e8b45b 与任务一致；同波开放分支恰 p2(2502)/p3(2501)；飞书加签官方口径=秒级时间戳进 HMAC key、空串消息、签名进 body（与训练知识不同，已按文档修正）| 通过 | 领号 0129
第2轮 | WP2：.alloc.json 登记段位 0129/0130 → alloc_migration --alloc 0129 → 水位 129 → 迁移文件 | `alembic heads`=0129 单头；`alloc_migration --check` rc=0（119 迁移）| 通过 | WP3 适配层
第3轮 | WP3/WP4/WP5：notification_channels 包（base/registry/webhook/dingtalk/feishu/wecom/markdown/email_digest）+ 模型词表/channel_config 列/新原因码 + 服务集成（validate_channel_subscription、握手门渠道化、_matches 去渠道闸、deliver_one 渠道化判定、update_subscription channel_config）+ 路由（channel/channel_config/secret 入参、掩码视图、健康 channel）| 首跑 156 例 → 70 失败 | 未通过 | 排查
第4轮 | 排查：发现文件内两个 _run_handshake_gate 定义（旧定义覆盖新签名）| 删除旧定义 → 86 失败→4 失败 | 部分通过 | 钉扎更新
第5轮 | 4 例旧语义钉扎按本波新语义更新（CHANNEL_NOT_IMPLEMENTED→CHANNEL_NOT_CONFIGURED、webhook-only 匹配→全渠道、清扫 dict +healed_retry×2）；SMTP 配置门前置于渠道配置门；导出 HANDSHAKE_PENDING | 全 6 文件 156 例通过（前后用例数 156→156）| 通过 | conftest 钉扎 + 新测试
第6轮 | WP8 测试文件（52 例）+ conftest GIS_SMTP_* 钉扎 + .env.example | 首跑 5 失败（转义/优先级/桩断言）→ 修复后 52 全过；全 workflow_runtime 872 例全过 | 通过 | WP7 前端
第7轮 | WP7：governance.ts wire + SubscriptionPanel 渠道选择器 + DeliveryHealthPanel 徽标 + i18n 两语言 20 新键 + SubscriptionChannels.test.tsx 15 例 | typecheck 2 错（Parameters 索引）→ 修复；vitest 47 全过（32 既有+15 新）；rg ": any" 0 命中 | 通过 | WP9 文档
第8轮 | WP9：ADR-0361 + 用户指南「IM 与邮件渠道」节 + 边界节新口径 + 词表节（0340 行后插 GLOSSARY_SECTION_ADRS 条目）+ CONTEXT 节（Ramp editor 节前插） | test_adr_numbering + contract 12 例全过 | 通过 | 收尾验收
第9轮 | 收尾验收：alembic 单头/alloc rc=0/preflight（generated_staleness RED=本波派生纪律预期，余全绿）/owner_isolation+auth_required 51 例/j92+j93 2 例/i18n 键集两命名空间相等/simulate_merge p2、p3 均 ok/接口取证 BREAKING=0 快照已还原/pnpm build rc=0 | debt ratchet：本波增量清零（对 notification_channels 全注解化），残余 +2/+8/+3 与 pristine master 完全一致（既有基线漂移/环境差异，非本波引入）| 通过（带记录） | review + PR
第10轮 | 独立对抗 review 返回（P0=0 P1=2 P2=6）→ 全部 P1 清偿（update 白名单门+消费面兜底；构造/传输异常拆 try 保可重试语义）+ P2×5 修 1 披露（webhook config 词表、wecom 不落明文、rotate 同步 sign_key、subject_prefix 拒 CR/LF、docstring 如实化、测试恒真/挂名修复）| v8 60×2 全过；workflow_runtime 880 全过；security+routes 75 全过；ruff/mypy 过；棘轮增量不变 | 通过 | 推送 + PR
结行 | rebase（master 未前移）→ 单头/领号复查过 → push → **PR #2504 创建（未合并，未读取任何检查状态）** | 全部验收项闭环；worktree 保留 | 完成 | ——
