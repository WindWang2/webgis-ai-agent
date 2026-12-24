# DECISIONS — P4 通知渠道扩展

D1 | **IM 平台加签密钥落 `channel_config.sign_key`（数据库明文）**：钉钉/飞书加签算法发送侧必须持明文（HMAC key/签名串成分），SHA-256 摘要不可逆推——webhook 的 digest-as-key 模型数学上不可复用。缓解：视图一律掩码（`SEC****abcd`）、不落日志、不入错误响应。| 替代案：加密存储（本波无 KMS 面不做）、拒绝加签（砍功能）| ADR-0361 WP2
D2 | **摘要节奏 = 正文窗口而非定时任务**：仓内无 beat（ADR-0356 纪律），daily/weekly 定义邮件正文聚合窗口；发送仍由事件触发的既有 attempt 链驱动。行级触发、窗口级正文——严格「每窗口至多一封」的窗口去重账本如实列为不做。| ADR-0361 WP5
D3 | **飞书用 text 而非 markdown**：官方自定义机器人消息类型列表（text/post/image/share_chat/interactive）无 markdown 类型——不发明接口。markdown 渲染底座在钉钉/企业微信使用。官方文档原文对照见 ADR-0361 表格。
D4 | **飞书 19021（签名失败）判可重试**：官方对策「重新生成 timestamp+sign 后可重试」，本实现每次尝试重签——重试语义成立；关键词/IP/请求体格式类判永久。
D5 | **IM 渠道握手改探针（probe）**：平台不回显挑战——POST 一条测试消息按平台判定；探针文本 `webgis workflow notification handshake`（平台若配关键词，需在关键词表内——用户指南如实写明）。email 无握手（配置面即门）。
D6 | **`_matches` 移除渠道闸**：enabled∧verified 即匹配，渠道只决定传输面——五渠道共用同一匹配矩阵（类型/严重/工作流过滤）。既有 webhook 行为零变化（同谓词子集）。
D7 | **重试链行自愈与首发自愈共用 `self_heal_count` 预算（≤3/行）**：语义统一「入队失败自愈已用预算」；next_attempt_at 同步推进防重复烧预算；last_reason_code/last_error 不改写。清扫任务体返回 dict 增 `healed_retry` 键（2 处精确断言测试同步更新——本波明示的语义变更）。
D8 | **SMTP 未配置 = 渠道门先于配置门**：订阅 email_digest 先查 SMTP env（`CHANNEL_NOT_CONFIGURED`）再查 recipients/cadence 词表——渠道不可用时配置细节无意义。发送面同语义落永久失败 `channel_not_configured`（订阅-发送之间 SMTP 下线的诚实落账）。
D9 | **邮件正文纯文本不经 markdown 转义**：邮件不是 markdown 信道——事件文本原样进 text/plain，HTML 部分经 `html.escape`；markdown 转义仅适用 IM 渠道。测试断言相应区分。
D10 | **pyproject.toml 增一条 per-file DTZ001 豁免**（test_v8_notification_channels.py）：投递表为 naive UTC 列边界约定（模型 `_utcnow` 同口径），新测试需构造 naive datetime；按 #1551 棘轮模式登记（tests/test_chat_history_routes.py 等同款先例）。pyproject 不在任何占用面/禁改清单内。
D11 | **不重生成派生文件**（本波纪律）：refresh --check 漂移 4 项（RELEASE_READINESS.json、generated-artifacts.json→CONTRACT_DRIFT_REPORT.*、lockfile-freshness 本机缺 uv、openapi-snapshot 显式闸）全部由本波 API/ADR/迁移变更所致，按「派生文件归 P1、合并后统一再生成」只取证不入库；pristine master 对照仅 lockfile-freshness 一项（环境限制）。preflight 的 generated_staleness RED 与此同源——全量输出贴 PR body，其余检查全绿。
D12 | **不新增端点**：创建/更新/健康既有端点以 additive 字段承载渠道面——PUBLIC_MUTATING_ALLOWLIST 零新增，归属矩阵零改动（test_api_auth_required + owner_isolation_matrix 原样通过为证）。
D13 | **收件人上限 10、邮件窗口截 20 条、SMTP 超时 10s**：防超长正文与失控配置；全部为服务层常量，词表外键一律 CHANNEL_CONFIG_INVALID 422。

## 官方文档对照（2026-12-22 抓取）

- 钉钉：open.dingtalk.com《自定义机器人安全设置》《自定义机器人发送群聊消息》——加签 `HMAC-SHA256(key=secret, msg=毫秒ts+"\n"+secret)`→Base64→urlencode→query；markdown 消息；errcode 表（310000/410100/-1 等）；20 条/分钟限流。文档为 JS 渲染 SPA，正文经其官方静态源 icms-document.oss-cn-beijing.aliyuncs.com 抓取。
- 飞书：open.feishu.cn/document/client-docs/bot-v3/add-custom-bot——加签 `HMAC-SHA256(key=秒ts+"\n"+secret, msg=空串)`→Base64→body 顶层 timestamp/sign；text/post 等类型（无 markdown）；code 表（19021/19022/19024/9499/11232）；body ≤20KB。
- 企业微信：developer.work.weixin.qq.com/document/path/91770 与 90313——无加签；markdown/text 等类型；errcode 表（93000/93001/45002/45009）；20 条/分钟。
