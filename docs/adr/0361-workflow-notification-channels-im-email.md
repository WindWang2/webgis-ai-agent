# ADR-0361：工作流通知渠道扩展——渠道适配层 + 钉钉/飞书/企业微信机器人 + 邮件摘要落地 + 重试链行自愈

**Date:** 2026-12-22
**Status:** 已实现
**Branch:** `zcode/p4-notification-channels-im-email-20261222-5b4e8b45`
**Baselines:** ADR-0356（通知出站——webhook 渠道语义零变化）· ADR-0359（投递强化——自愈的续篇）· ADR-0202（出站策略，只读消费不变）· origin/master `5b4e8b45b`

## Context

ADR-0356 的渠道词表登记了 `webhook` 与 `email_digest` 两项，但 email_digest
无实现（服务层以 `CHANNEL_NOT_IMPLEMENTED` 如实拒收）；ADR-0359 把「IM 专用
适配」「邮件渠道」「重试链行（retrying 有 next_attempt_at 账面）的自动自愈」
列为 Out of Scope。本 ADR 把三项不做清偿：

1. **渠道适配层**：新增 `app/services/workflow_runtime/notification_channels/`
   包——每渠道只实现「构造请求」（`build_request`/`probe_request`）与「判定
   响应」（`classify`）两个动作，由 `CHANNEL_ADAPTERS` 注册表索引；适配器零
   网络 IO，出站统一经既有 `http_post_signed`（`make_safe_session
   (allow_private=False)`，SSRF/egress 只消费不修改——ADR-0202 纪律不变）。
   既有 webhook 渠道搬运为 `WebhookAdapter`：`t=,v1=` 签名头、2xx 判定、
   异常分类全部零变化（156 例既有通知测试原样通过为证据）。
2. **三家 IM 渠道**：钉钉、飞书、企业微信自定义机器人——目标地址限定各
   平台官方主机白名单（叠加既有 SSRF 校验双门串联）、按平台规则加签、事件
   渲染为平台支持的消息类型（正文转义）、按平台返回码判定
   成功/可重试/永久失败（原因码 `channel_permanent` + 平台原始码落
   `last_error`）。
3. **邮件摘要渠道落地**：标准库实现（`smtplib` + `email.message`，零新增
   依赖）；SMTP 未配置时订阅面 `CHANNEL_NOT_CONFIGURED`（typed 422）。
4. **重试链行自愈**：ADR-0359 只覆盖「首发无尝试」（pending ∧
   attempt_count=0）行；本波扩展到「retrying ∧ next_attempt_at 已过期 ∧
   无在途任务」行——重试入队失败/broker 丢消息不再依赖手动重投兜底。

## Decision

### WP2 数据面（迁移 0129）

- `workflow_notification_subscriptions.channel_config`：**可空 JSON 列**——
  各渠道私有配置（email：`recipients`/`cadence`/`subject_prefix`；IM：
  `sign_key`）。可空 = webhook 既有行零变化；additive 幂等 DDL（0128 同款
  守卫）；`ck_wfnotifsub_channel` CheckConstraint 扩为五渠道（SQLite 走
  `batch_alter_table`，PG 直 ALTER——`a1b2c3d4e5f6` 同款方言分叉）；downgrade
  对称；单头。
- **IM 平台加签密钥的存储取舍**：钉钉/飞书的加签算法在发送侧必须持
  **明文** secret（key 或签名串组成部分）——SHA-256 摘要数学上不可逆推。
  因此 IM 渠道的平台密钥落 `channel_config.sign_key`（数据库明文），视图
  投影一律掩码（`SEC****abcd`），任何接口不回显明文、不落日志；webhook
  渠道仍走「摘要即密钥」（digest-as-key）模型不变。这是两套密钥模型并存
  的显式决策：自签 webhook 对称（接收方可验签），平台加签非对称（平台
  持验签权）。

### WP3/WP4 渠道适配与三家 IM（官方文档对照）

按官方文档原文核对（抓取日期 2026-12-22）：

| 项 | 钉钉 | 飞书 | 企业微信 |
|---|---|---|---|
| 文档 | open.dingtalk.com「自定义机器人安全设置」「自定义机器人发送群聊消息」 | open.feishu.cn/document/client-docs/bot-v3/add-custom-bot | developer.work.weixin.qq.com/document/path/91770（群机器人）+ 90313（全局错误码） |
| 主机白名单 | `oapi.dingtalk.com` | `open.feishu.cn` | `qyapi.weixin.qq.com` |
| 加签 | `HMAC-SHA256(key=secret, msg=毫秒时间戳+"\n"+secret)`，Base64 后 **URL-encode**，拼 query `&timestamp=&sign=` | **相反**：`HMAC-SHA256(key=秒级时间戳字符串+"\n"+secret, msg=空串)`，Base64 不 URL-encode，`timestamp`/`sign` 放**请求体顶层** | **无**（key 即在 URL） |
| 消息 | `msgtype=markdown`（title+text） | 官方类型为 text/post/image/share_chat/interactive，**无 markdown 类型**——用 `text` | `msgtype=markdown`（content ≤4096B） |
| 成功 | `errcode==0` | `code==0`（旧协议 `StatusCode==0` 同判） | `errcode==0` |
| 永久失败 | 310000（关键词/加签/IP 白名单）、400013/400101/400102/400105/400106、430101~430104 | 19022（IP）、19024（关键词）、9499（请求体格式） | 93000（URL 不合法/被移除）、93001、45002 |
| 可重试 | 410100（限流）、-1（繁忙）等 | 19021（签名失败——官方对策「重新生成 timestamp+sign 后可重试」，本实现每次尝试重签故判可重试）、11232（限流） | 45009（限流）等 |
| 限流 | 20 条/分钟，超限封 10 分钟 | 100 次/分钟、5 次/秒、body ≤20KB | 20 条/分钟 |

三家均支持 `{"errcode":"0"}` 字符串形态（int 强转判定）。正文统一经
`markdown.escape_markdown`（commonmark 反斜杠转义子集 + 换行折叠）——事件
载荷的用户派生文本不得注入 markdown 结构（@人/链接/标题）。

固定签名向量（可手算，tests 钉扎）：
- 钉钉：`ts=1700000000000, secret="SECtest1234567890"` →
  `OlY4D3DeSyEApeL6Jt0WKSv4Ba33VsvixmcZAoyTGGM%3D`；
- 飞书：`ts=1700000000, secret="FEISHUsecret01"` →
  `e1XpxjQQAg+d82U9UxZ/j6HohcCVtMjycl5Ivh0TCy0=`。

握手门控渠道化：webhook 保持挑战回显（`challenge`）；IM 用**探针**
（`probe`——POST 一条 text/markdown 消息，平台判定 ok 才 verified；平台若
配置了关键词校验，探针文本须命中关键词）；email 无握手（`none`——订阅面
配置门即门控）。`_run_handshake_gate` 注入契约不变
（`(target_url, *, secret_digest) -> (ok, info)`）。

### WP5 邮件摘要渠道

- **触发与节奏的取舍**：仓内无 beat（ADR-0356 纪律：无新增调度器）——
  `cadence` 不是定时任务而是**正文窗口**：`daily`=UTC 当日零点起、
  `weekly`=近 7×24h。每条命中投递行照常走既有 attempt 链，发送时把窗口内
  该订阅命中的事件（类型/严重程度/工作流过滤同 `_matches`）**汇总成一封
  邮件**（触发事件标头条，窗口截 20 条防超长正文）。
- **格式**：`email.message.EmailMessage` multipart/alternative——纯文本 +
  `html.escape` 后 HTML 双份；Subject/From/To 信头齐备。
- **收件人**：`recipients` 逐个形状校验（≤10 个），订阅面 422、发送面同
  形校验（防库内脏数据出站）。
- **SMTP 配置**：环境变量 `GIS_SMTP_HOST/PORT/FROM/USER/PASSWORD/TLS`
  （写入 `.env.example`；tests/conftest `_ENV_BASELINE` 钉空串/0——测试进程
  绝不持真实凭据）。三要素齐备（host ∧ port>0 ∧ from）= 渠道可用；未配置
  时订阅面 `CHANNEL_NOT_CONFIGURED`、发送面永久失败
  `channel_not_configured`（订阅-发送之间 SMTP 下线的诚实落账）。
- **测试**：进程内最小 SMTP 桩（`socketserver` 线程 + 127.0.0.1 随机端口）
  收信断言信封/信头/双正文——出站零外网。

### WP6 重试链行自愈

`requeue_expired_retry_deliveries`（姊妹函数于
`requeue_unattempted_deliveries`）：`retrying ∧ next_attempt_at <
now-60s ∧ self_heal_count<3` → 条件 UPDATE 扣预算（status/过期窗/预算都进
WHERE；rowcount=1 才入队）→ countdown 0 交既有任务体再投。`next_attempt_at`
同步推进（防每轮重复烧预算）；`last_reason_code`/`last_error` 原样保留
（清扫器「不改写既有结果字段」纪律）。认领门保证「迟到但活着」的原任务
与本自愈绝不双发。清扫任务体新增第三分支，返回 dict 增加 `healed_retry`
键（两处精确断言测试同步更新）。

### WP7 前端

- 渠道选择器（原生 `<select>` 键盘可达）按渠道渲染字段：IM = URL + 可选
  加签密钥（password 型输入）；email = 收件人（逗号分割）/节奏/主题前缀，
  URL 隐藏；webhook = 现状不变。
- 行与健康视图展示渠道徽标 + **掩码配置**（`channel_config_masked`）——
  sign_key 只回显 `SEC****abcd` 形掩码，任何接口不回显明文。
- 零新增端点 → `PUBLIC_MUTATING_ALLOWLIST` 零新增（全部 mutating 路由
  沿用既有 auth-enforcing Depends）；健康/订阅投影新增字段全部 additive。

## Consequences

- 词表/CheckConstraint/注册表/适配器四处同步扩渠道——新渠道必须同时落
  四处（`test_registry_covers_full_word_list` 钉扎注册表与词表一致）。
- `_matches` 渠道闸移除：enabled∧verified 即匹配，渠道只决定传输面——
  email/IM 订阅开始真实接收投递行（webhook 行为零变化）。
- IM 渠道 `channel_config.sign_key` 为数据库明文（掩码纪律兜底视图面）；
  webhook 渠道的 digest-as-key 模型不变。
- 邮件摘要为「行级触发、窗口级正文」——每封邮件含窗口汇总；严格「每窗口
  至多一封」需要新的窗口去重账（本波不做，如实披露）。
- 重试链行自愈与首发自愈共享 `self_heal_count` 预算（3 次/行）——预算
  耗尽仍以手动重投兜底。
