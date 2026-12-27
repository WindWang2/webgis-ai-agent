# PLAN — 渠道生命周期规格（WP1 交付物）

> 本文件是渠道适配层的规格真值：任何渠道（既有 webhook、三家 IM、邮件摘要）的
> 生命周期各阶段在此统一定义；实现与测试以此对照。

## 0. 分层架构

```
notification_delivery.py（状态机唯一事实源，不改语义）
        │  post(url, body, secret_digest, timeout_s, extra_headers)
        ▼
app/services/workflow_runtime/notification_channels/   （本波新增包）
  ├─ base.py        ChannelAdapter 协议 + ChannelRequest/ChannelVerdict
  ├─ registry.py    CHANNEL_ADAPTERS 注册表（channel 名 → 适配器）
  ├─ webhook.py     既有 webhook 渠道（行为零变化的搬运）
  ├─ dingtalk.py    钉钉机器人
  ├─ feishu.py      飞书机器人
  ├─ wecom.py       企业微信机器人
  ├─ email_digest.py 邮件摘要（标准库 smtplib）
  └─ markdown.py    三家 IM 共用的 markdown 子集渲染器（正文转义）
```

- 适配器只做两件事：**构造请求**（`build_request`：URL/headers/body）与
  **判定响应**（`classify`：status+文本 → ok / retry / permanent + 原因码）。
- 适配器不做网络 IO——统一由既有 `http_post_signed`（make_safe_session
  出站会话，SSRF+egress 只消费不修改）执行。
- webhook 渠道经适配层调用后行为零变化：同样的 `t=,v1=` 签名头、同样的
  2xx 判定、同样的异常分类（既有 74 例 outbound 测试原样通过为证）。

## 1. 渠道生命周期（六阶段规格）

### 1.1 订阅校验（create/update）
- channel 必须在 `SUBSCRIPTION_CHANNELS`（词表 + CheckConstraint 同步扩充）。
- 每渠道按适配器声明校验目标：
  - webhook/email_digest：现状不变（webhook URL 形状 + 出站策略；email 无 URL 语义）。
  - IM 渠道：target_url 必须落在该平台**官方主机白名单**（精确 host 匹配），
    再叠加既有 `validate_target_url`（egress + SSRF allow_private=False）——白名单
    在前，SSRF 在后，双门串联。
  - email_digest：`channel_config.recipliers`（收件人列表）逐个 RFC 形状校验；
    target_url 置空串。
- 每渠道按适配器声明校验 `channel_config`（JSON 列，可空）：
  - dingtalk/wecom/feishu：可选 extra 键一律拒绝（固定词表）。
  - email_digest：`recipients`（必填非空，≤10 个）、`cadence`（daily|weekly，
    必填）、可选 `subject_prefix`。
- **配置门**：email_digest 需要 SMTP 环境变量齐备（host/port/from），缺 →
  `CHANNEL_NOT_CONFIGURED`（422）。
- 握手门控：webhook/IM 渠道沿用既有 challenge 握手（IM 平台不回显 challenge →
  IM 渠道握手改为**连通性验证**：GET 不可用则用最小 POST，2xx 即 verified——
  不改 `_run_handshake_gate` 语义，由适配器声明 `handshake_mode`）。
  email_digest 无目标 URL → 握手跳过，直接 verified（配置面校验即门）。

### 1.2 握手 / 连通性验证
- `handshake_mode=challenge`（webhook）：现状不动。
- `handshake_mode=probe`（三家 IM）：POST 一条 `{"msgtype":"text","text":{"content":"..."}}`
  探针（带签名如平台要求），平台返回「成功」判定即 verified。平台对探针的
  非成功响应（关键词未命中 errcode=310000 等）→ failed。
- `handshake_mode=none`（email_digest）：恒 verified。

### 1.3 发送
- 统一入口 `deliver_via_channel(sub, body_text, headers)`：
  适配器 `build_request` → `http_post_signed`（保留 `X-WebGIS-Event-Id`/
  `X-WebGIS-Delivery-Id` 头与既有签名头——接收方语义不变）→
  适配器 `classify(status, text)`。
- email_digest 走 `smtplib.SMTP`（标准库），不经 http_post_signed；
  测试注入 `smtp_sender` 可调用桩。

### 1.4 响应判定
- 适配器返回 `ChannelVerdict{ok: bool, retryable: bool, reason_code: str}`：
  - ok → success；
  - retryable → 既有指数退避重试链；
  - permanent → failed 终态（不重试），reason_code 落 `last_reason_code`。
- 平台判定表（详见各适配器 docstring 与 DECISIONS.md 文档对照）：
  - 钉钉：`errcode==0` → ok；`310000`（关键词/签名等）→ permanent；
    网络/超时 → retry；其他非 0 → retry。
  - 飞书：`code==0`（或旧 `StatusCode==0`）→ ok；`19021`（key 无效）等
    配置类 → permanent；限流/服务端错 → retry。
  - 企业微信：`errcode==0` → ok；`93000`（invalid webhook url）等 →
    permanent；其他 → retry。
- `REASON_CHANNEL_PERMANENT`（新词表值）：永久失败原因统一带平台原始码。

### 1.5 重试与自愈
- 重试链：既有 `MAX_ATTEMPTS=5` 指数退避不动；permanent 判定跳过重试直接 failed。
- 自愈（WP6）：`requeue_retrying_deliveries` —— `retrying ∧ next_attempt_at`
  已过期（cutoff 窗 `SELF_HEAL_WAIT_S`）∧ attempt_count≥1 ∧ self_heal 预算
  未耗尽 → 条件 UPDATE 扣预算 → countdown 0 重入队。与首发自愈同批清扫任务。

### 1.6 健康展示
- `delivery_health` 增加 channel 维度投影（channel 字段）；IM/email 渠道的
  原因码即平台判定原因码；密钥/口令不落任何投影（掩码纪律：视图只出
  `channel_config_masked` —— recipients 计数、cadence、host，无 secret）。

## 2. 数据面（迁移 0129）
- `workflow_notification_subscriptions.channel_config`：JSON 可空列——
  各渠道私有配置（email：recipients/cadence/subject_prefix；IM：无必需键，
  预留）。downgrade 对称 drop。
- 渠道词表 CheckConstraint 扩为 5 渠道；模型 `SUBSCRIPTION_CHANNELS` 同步。

## 3. 环境变量（email；全部钉扎空串入 conftest baseline）
- `GIS_SMTP_HOST` / `GIS_SMTP_PORT`（默认 0=未配置）/ `GIS_SMTP_USER` /
  `GIS_SMTP_PASSWORD` / `GIS_SMTP_FROM` / `GIS_SMTP_TLS`（0/1）。
- 未配置判定：host 空 或 port 0 → `CHANNEL_NOT_CONFIGURED`。

## 4. 测试矩阵（WP8 ≥44 后端 + ≥14 前端）
- 适配层 ≥6：注册表完整性、webhook 适配行为零变化、verdict 映射、
  markdown 渲染转义、未知渠道兜底。
- 三家 IM 各 ≥6：主机白名单（正/负）、签名向量（固定可手算）、响应判定
  （ok/retry/permanent）、探针握手。
- email ≥10：配置门、收件人校验、窗口汇总、纯文本+HTML、桩 SMTP 收信。
- 自愈 ≥6：过期 retrying 行接管、预算扣减、未过期不动、终态不动、并发安全。
- 端点与守卫 ≥4：新端点 auth-enforcing、归属 404、词表 422。
- 前端 vitest ≥14：渠道选择器字段切换、掩码回显、健康按渠道。
