# 生成文件目录与交付运维（GOAL-20261130-02）

生成文件目录（`/api/v1/files/*`）是 #2289 会话文件面板的生产化延伸：
统一 File ID 投影、生命周期状态、短时下载票据、受控批量收取与安全预览。
本页记录运维语义与故障排查；不改变既有权威（artifact ledger / reports 表 /
data-delivery receipt / durable jobs / georef state / brief release）。

## 端点与语义速查

| 端点 | 语义 | 关键约束 |
|---|---|---|
| `GET /files/sessions/{sid}` | 会话目录 v2（分页/过滤） | keyset cursor 稳定排序；`limit≤500`；缺省（无 limit）返回全量与旧端点同形 |
| `GET /chat/sessions/{sid}/generated-files` | 旧目录（#2289） | 字节兼容，未改 |
| `GET /files/detail?file_id=` | 单文件权威详情 | 授权在各权威解析器内复核；统一 404 不泄漏存在性 |
| `POST /files/download-ticket` | 铸造短时下载票据 | TTL 600s（≤3600s）；绑定 `u:{user}` 或 `s:{owner_digest}:{session}`；铸造须过真实授权 |
| `GET /files/download?...` | 票据兑换 → 流式交付 | FileResponse（Range/206/416/ETag）；票据=单资源能力；带真实身份的跨主体重放 404 |
| `POST /files/batch-collection` | 受控组包收取 | ≤50 文件 / 总字节 ≤2GiB / 单成员 ≤1GiB；ZIP_STORED（不二次压缩）；manifest.json 入包 |
| `GET /files/batch-download?...` | 整包一次性兑换 | 进程内登记；兑换即注销（防重放）；服务重启未兑换的包自然作废 |
| `GET /files/preview?file_id=` | 安全预览 | image/pdf 预算内 inline；text 有界截断；geojson 结构化画像；未知格式仅下载 |
| `GET /files/projects/{id}` | 项目范围目录 | 复用项目 membership + delivery 四链授权 |

## 生命周期状态（投影，非第二状态机）

`ready / pending / verifying / failed / cancelled / expired / superseded / stale /
corrupt / unavailable / unknown` —— 全部从权威推导：

- delivery：DurableJob.status（pending/queued/running/cancelling→pending；
  failed；cancelled；stale→expired；completed+receipt→成员 ready）。
- report：reports.status（pending/processing→pending；failed→failed；
  completed+path 校验→ready / 字节缺失→unavailable）。
- export：artifact ledger 状态（valid/stale/expired/superseded/failed）+
  字节存在性；owner sidecar fail-closed。
- georef：state.json（active_job→pending；latest_artifact+字节→ready）。
- brief：map_brief_releases.status。

**下载资格 = ready 类状态 + 实际字节 + 授权**。取消/失败永不铸币；晚到
success 不复活（durable jobs 终态收敛既有纪律）。

## 物化证据（evidence）

- 列表：stat 级（大小/存在性）+ 权威自带 sha（delivery receipt 成员、
  georef state）。**不做逐文件全量 hash**（10k 目录 × 大字节 = 阻塞面）。
- detail：≤64MB 预算内全量 sha256 复核，结果按 `(path, mtime, size)` 有界
  LRU（1024）缓存；超预算 → 显式 `verified_outcome=None`（诚实未知）。
- 下载端（FileResponse 流式）与交付端（receipt 白名单 + sha 头）维持
  既有权威校验；corrupt 判定来自权威（如 georef 下载前 sha 复验 409）。

## 保留 / 清理语义（不新增 GC）

- 本线**不新增**删除/GC 通道。物理清理由既有权威执行：exports 目录策略
  （`.owner` sidecar）、artifact_registry GC（`ref:export/*` 永不 unlink）、
  delivery staged 清理、reports 生命周期、session_data TTL。
- 目录投影如实反映权威结果：字节被 GC → `unavailable`（`download_url=null`）；
  ref 过期 → `expired`。历史消息链接指向已清理文件 → 下载端 404。
- 批量包（batch archive）为临时传输物：兑换后注销；进程重启未兑换即作废；
  未兑换包不进入任何目录投影。

## 故障排查

| 症状 | 检查 |
|---|---|
| 目录里文件 `unavailable` | 权威字节是否被 GC/移动；owner sidecar 是否可读（fail-closed） |
| 票据兑换 404 | sig/exp/binding 三参是否完整回传；是否跨主体携带身份重放；文件是否在铸票后被删除 |
| 批量 422/逐项 rejected | 单项授权失败（typed reason）；超 1GiB 单成员 → 建议单文件票据下载 |
| 预览仅下载（content=null） | 未知格式/超预算/pending —— 有意降级，非故障 |
| 匿名会话不可下载 | 铸票须带 X-Session-Token；兑换用原生导航（无 header）——确认前端走票据分支 |

## 安全语义备忘

- 票据签名：HMAC-SHA256 域分离 `webgis:download-ticket:v1`（与静态 URL
  签名/JWT 不同命名空间）；签名覆盖 `file_id|disposition|binding|exp`。
- 兑换每次都做资源归属复核（签名只证明"发过"）；owner rotate 后旧匿名
  票据在 TTL 内仍可兑换（能力语义，与既有 export 签名 URL 同级；TTL 600s
  窗口远小于旧的 3600s）。
- 日志面不得记录完整票据 query（sig）；审计不含签名/文件内容/绝对路径。
