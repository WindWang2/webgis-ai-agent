# 工作流通知出站订阅用户指南（ADR-0356）

> 基线：ADR-0341 的通知事件总线只有应用内清单。本指南描述的出站渠道
> 让通知**主动送达**你的 Webhook 接收端——告警平台、IM 桥、自动化网关。
> 入口：工作流详情 → 指标 tab → 通知面板下方的「出站订阅」区。

## 订阅规则

订阅是**项目级**规则：当项目内发生匹配的通知事件时，系统向你登记的
Webhook 地址 POST 事件载荷。每条订阅可以组合四个过滤维度：

- **工作流**（可选）：只投递某一工作流产生的事件；
- **事件类型**：`budget_threshold_exceeded`（预算超阈值）/
  `sla_breached`（SLA 违约）/ `sla_recovered`（SLA 恢复）/
  `template_version_available`（模板上游新版本）——不选 = 全部类型；
- **严重程度**：info / warning / critical——不选 = 全部。严重程度由
  事件类型静态推导：SLA 违约 = critical、预算阈值 = warning、其余 info；
- **投递渠道**：当前仅 **Webhook**（邮件摘要渠道已登记但**尚未实现**
  ——本仓库没有邮件发送配置与实现，界面如实说明，不静默降级）。

每个项目最多 **20 条**订阅；超上限创建会被拒绝
（`SUBSCRIPTION_LIMIT_EXCEEDED`）。

## 密钥与签名校验

创建订阅时系统生成密钥，**明文只显示一次**（创建或轮换的响应里）——
请立即保存。仓库只存 SHA-256 摘要，之后无法再查看；遗失只能轮换。

每次投递的请求头：

```
X-WebGIS-Signature: t=<unix 时间戳>,v1=<HMAC-SHA256 十六进制>
X-WebGIS-Event-Id: <通知 id>
X-WebGIS-Delivery-Id: <投递 id>
Content-Type: application/json
```

接收方校验步骤（与仓库参考实现 `verify_signature_reference` 一致）：

1. 从头取出 `t` 与 `v1`；
2. 计算 `message = str(t).encode() + b"." + <原始请求体>`；
3. 以 `bytes.fromhex(sha256(明文密钥).hexdigest())` 为键做 HMAC-SHA256
   ——等价地直接对明文密钥做 `sha256` 取**原始字节**为键；
4. 用 `hmac.compare_digest` 比对 `v1`；
5. 拒绝时间戳偏差超过 ±300 秒的请求（防重放）。

### 固定测试向量（ADR-0359）

照文档实现后，先用下面这组**固定向量**自测——校验结果必须是 `valid`：

| 项 | 值 |
|---|---|
| 明文密钥 `SECRET` | `whsec_vec20261220_deadbeefcafe0123456789` |
| 时间戳 `t` | `1797724800`（= 2026-12-20T00:00:00Z） |
| 请求体 `BODY` | `{"type":"workflow_notification","id":"wfnt_vec1","event_type":"budget_threshold_exceeded","severity":"warning","project_id":"proj-vec","created_at":"2026-12-20T00:00:00","payload":{"budget_id":"b-vec-1","workflow_id":"wf-vec"}}` |
| 期望签名 `v1` | `32a090d5832711961c263a8b9b656dc63f48974a13958d7d8db90cf861a4c2de` |
| 期望头（原样） | `t=1797724800,v1=32a090d5832711961c263a8b9b656dc63f48974a13958d7d8db90cf861a4c2de` |

独立校验示例（**只依赖 Python 标准库**，与本仓库代码零关联——复制即可
运行；`pytest` 与 CI 用同一组向量钉住本节与仓库实现的一致性）：

```python
import hashlib
import hmac

def verify_webgis_signature(secret, timestamp, body, signature):
    """独立实现：密钥 = sha256(明文) 原始字节；消息 = t + "." + body；
    HMAC-SHA256 十六进制与 v1 常量时间比较。"""
    key = hashlib.sha256(secret.encode("utf-8")).digest()
    message = str(timestamp).encode("utf-8") + b"." + body.encode("utf-8")
    expected = hmac.new(key, message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

# ── 固定测试向量 ─────────────────────────────────────────────────────
SECRET = "whsec_vec20261220_deadbeefcafe0123456789"
TIMESTAMP = 1797724800  # 2026-12-20T00:00:00Z
BODY = ('{"type":"workflow_notification","id":"wfnt_vec1",'
        '"event_type":"budget_threshold_exceeded","severity":"warning",'
        '"project_id":"proj-vec","created_at":"2026-12-20T00:00:00",'
        '"payload":{"budget_id":"b-vec-1","workflow_id":"wf-vec"}}')
EXPECT_V1 = "32a090d5832711961c263a8b9b656dc63f48974a13958d7d8db90cf861a4c2de"

assert verify_webgis_signature(SECRET, TIMESTAMP, BODY, EXPECT_V1) is True
# 篡改任一字节即失效：
assert verify_webgis_signature(SECRET, TIMESTAMP, BODY + " ", EXPECT_V1) is False
print("signature ok")
```

另两点接收方纪律：①时间窗检查独立于签名——`abs(now - t) > 300`
即拒绝（示例省略了时钟读取，生产实现请加上）；②头解析按逗号切分
`k=v` 取 `t` 与 `v1`（对 `v1` 以外的未知键忽略）。

## 握手验证

创建订阅、修改目标地址、轮换密钥，或对从未通过验证的订阅请求启用时，
系统先向目标地址 POST 一次挑战：

```json
{"type": "workflow_notification_handshake", "challenge": "<随机 hex>"}
```

你的接收端需要**以 2xx 状态码回显相同的 `challenge` 值**（响应体
JSON 里带 `{"challenge": "<同样的值>"}`）。握手未通过时订阅保持
**禁用**——这是硬约束，防止事件被投给写错的地址或不声明接收的端点。
修复接收端后，在面板上重新启用即会触发新的握手。

## 投递与重试

- 同一事件对同一订阅**至多投递一次**（数据库唯一索引即幂等锚）；
- 失败（非 2xx / 超时 / 连接错误）按指数退避重试：30s → 2min → 8min
  → 32min，最多 **5 次**尝试后标记 `failed` 并停止；
- 订阅被停用、删除或握手失效后，在途投递记 `failed(disabled)` 不再发出；
- **在途卡死自恢复**（ADR-0359）：投递进行中（delivering）若超过
  两分钟无任何更新（worker 在发送途中崩溃），清扫器会把它判为
  「结果未知」（原因码 `lease_expired`，既有记录字段原样保留）并
  **用同一投递标识**自动再投一次——接收方按 `X-WebGIS-Delivery-Id`
  去重即可，无需人工；
- **入队失败自愈**（ADR-0359）：投递记录已创建但首发任务丢失（入队
  失败）时，超过一分钟仍无尝试记录的行会被自动补队（每条记录至多
  自愈 3 次），无需手动重投；
- 面板中可展开每条订阅的**投递历史**（最近 20 条：状态、原因码、
  尝试次数、时间）。**手动重投**追加一条全新的投递记录（账本是
  append-only：原记录与其失败证据原样保留，新记录链序递增、计数
  归零）——所以重投后你会看到记录**多了一条**而不是旧记录被改写。
  进行中的投递（delivering）若仍在在途会被拒绝重投；若它因 worker
  崩溃卡死（超过两分钟无更新），手动重投与自动清扫都能恢复——
  手动重投把旧记录转为 `superseded`（被取代）终态并开新链。

## 投递健康（ADR-0359）

通知面板的「投递健康」区给出每条订阅的只读体检（点「加载健康」拉取）：

- **成功率**：最近 20 条投递中成功的占比（原生 SVG 条形 + 百分比；
  窗口内无投递时如实显示「窗口内无投递」，不虚构 100%）；
- **最近失败**的原因码（`http_error` / `timeout` / `connection_error`
  / `lease_expired` …）；无失败记录会如实说明；
- **滞留投递中**：超过两分钟无更新的 delivering 行数（>0 时显示徽标
  ——清扫器会在下个周期接管它们）；
- **下次重试**时间：当前排定的最早重试时刻。

该接口是项目级只读面（归属校验，非项目成员不可见），不暴露任何密钥
材料。

## 出站策略（内网接收方注意）

目标地址必须是 `http`/`https` 绝对地址，且通过仓库统一的出站策略
（SSRF 防护 + 部署级 egress）：

- **私网 / 环回 / 链路本地 / 云元数据地址一律拒绝**——例如
  `http://192.168.x.x`、`http://10.x.x.x`、`http://169.254.169.254`；
- air-gapped 部署的 allowlist 模式下，未登记的主机同样被拒；
- 受信内网接收方的配置出口由出站防护工作流负责——在该配置落地前，
  本功能不放宽任何私网限制。

## 边界（诚实口径）

- 不做跨组织订阅；不做短信与即时通讯的专用适配；
- 邮件摘要渠道未实现（如实登记，不引入新依赖）；
- 无 WebSocket / SSE 实时推送面——出站仅 webhook 单渠道。
