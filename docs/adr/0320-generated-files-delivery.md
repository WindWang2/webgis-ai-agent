# ADR-0320: 生成文件统一目录、生命周期投影与短时下载票据

- status: Accepted
- date: 2026-12-01
- relates-to: ADR-0211（Export Artifact Lineage）、ADR-0082（artifact ledger）、ADR-0052（durable jobs）、ADR-0138（API v2 分页语义）、G18（数据交付 receipt 权威）
- line: GOAL-20261130-02（分支 `zcode/goal-generated-files-lifecycle-20261130-*`）

## Context

#2289 交付了会话生成文件面板（export/report/delivery 三类聚合 +
鉴权下载），但生产化存在结构性缺口：

1. **归档漏点**：`_EXPORT_NAME_RE` 白名单只接受 png/jpg/jpeg/svg/pdf，
   GeoJSON / 时序动画（apng/gif/zip）/ GeoTIFF 等真实可下载成品在下载链
   可达、会话台账隐身；GeoJSON 导出路由不记录血缘。
2. **生成中不可见**：目录只聚合 completed 交付 —— queued/running/
   failed/cancelled 作业在 UI 完全隐身，"文件在哪/什么状态"不可答。
3. **大文件 Blob 面墙**：`authenticated-download` 全部经
   `apiFetchBlob`（`response.blob()`）—— 几百 MB 交付文件全量进 JS 堆；
   匿名会话（X-Session-Token 在 header）无法走浏览器原生下载。
4. **无生命周期语义**：`GeneratedFileItem` 只有二值 `download_url`，
   大小/状态/媒体类型/证据缺失；"失败/取消/过期"与"就绪"不可区分。
5. **无批量收取 / 无安全预览 / 无 Agent 文件工具**。

## Decision

### 1. 投影而非第二权威（identity/catalog）

稳定 File ID 沿用 #2289 既有格式（`ref:export/{filename}` /
`report:{id}` / `delivery:{job}:{member}`），新 kind 用显式前缀
（`georef:{artifact_id}` / `brief:{release_id}`）。filename 与签名 URL
永不作为身份。`app/services/generated_files/` 是**只读投影层**：状态、
大小、sha、来源链一律从既有权威（artifact ledger / reports 表 /
delivery receipt / durable jobs / georef state / brief release）推导，
不持久化、不发明第二状态机。生产者接线走最小 additive 接缝：
`_EXPORT_NAME_RE` 扩展名族（charset 边界不变）+ GeoJSON 导出记录血缘
（ADR-0211 既有模式）。

### 2. 生命周期投影 + 有界证据

状态词汇 `ready/pending/verifying/failed/cancelled/expired/superseded/
stale/corrupt/unavailable/unknown`，全部权威推导。**下载资格 =
ready 类状态 + 实际字节 + 授权**；未完成作业可见但永不铸币（晚到
success 不复活 —— durable jobs 终态收敛纪律）。证据分级：
`producer_receipt`（回执 sha）/ `state_sha256` / `stat_only` / `none`；
列表只做 stat 级（10k 目录不做逐文件全量 hash），detail 按预算（≤64MB）
深度复核并按 `(path, mtime, size)` 有界 LRU 缓存；未知≠空、≠ready。

### 3. 短时下载票据（传输层核心）

问题：下载授权在 header（Bearer / X-Session-Token），浏览器原生导航
无法携带；大文件只能全量 Blob。方案：`POST /files/download-ticket`
以**真实调用方身份**过权威解析器后签发 HMAC 能力 URL
（域分离 `webgis:download-ticket:v1`，TTL 600s ≤3600s），签名覆盖
`file_id|disposition|binding|exp`；binding = `u:{user_id}` 或
`s:{owner_digest}:{session_id}`（DB 只存 owner digest，不可反向）。
`GET /files/download` 兑换：验签 → 以票据派生身份**再过解析器**
（签名只证明"发过"，资源归属每次复检）→ FileResponse 流式
（继承 Accept-Ranges/ETag/If-Range/206/416）。真实身份在场时与票据
绑定不一致 → 404（跨主体重放在两个方向都拒绝）。前端 32MiB 阈值：
大文件票据+原生导航（字节不进 JS 堆，浏览器接管进度/续传），小文件
保持 Blob 路径（refresh-on-401 机制不变）。

### 4. 批量收取 / 预览 / Agent 工具 / 项目范围

- 批量：逐文件权威授权 → `ZIP_STORED` 传输组包（**不二次压缩**，
  与 #2293 可复现工程包严格区分）→ 包内 manifest（file id/字节/sha/
  来源）→ 一次性票据兑换；帽 50 文件 / 2GiB 总量 / 1GiB 单成员；
  预算超限无半成品。
- 预览：image/pdf 预算内 inline、text 族有界行/字节 + 显式截断、
  geojson 结构化画像、delivery 成员画像取自 receipt（不重解析字节）；
  未知格式仅下载。
- Agent 工具（既有 ToolRegistry，refs-only）：列表/详情/收取资格 ——
  不返回签名 URL、票据、磁盘路径或字节。
- 项目范围：复用项目 membership + delivery 四链授权聚合，统一 404。

## Consequences

- 旧端点/旧契约字节不变（`GeneratedFileItem` 只加可选字段；#2289 面板
  继续工作）；v2 端点为 additive 版本化投影。
- 匿名票据在 TTL 内可重放（断点续传需要）—— 与既有 export 签名 URL
  （1h）同一信任级、更短窗口；owner rotate 后旧票据在 TTL 内仍可兑换
  是接受的能力语义残留（文档明示）。
- 批量包为临时传输物：兑换即注销、不入目录投影。
  （2026-12-08 F-20 修订：原"进程重启作废"废止 —— 整包改为
  `DATA_DIR/batch_collections` 共享 staging + 自包含 HMAC 票据 +
  原子 rename 认领；多副本/冷进程可兑换，一次性语义不变。）
- 已知边界：atlas manifest（stem 含点号）仍不入台账（任务中心可见）；
  时序动画沿用任务中心分发未接血缘（见 PR 未验证项）；无新 GC/删除通道
  —— 物理清理由既有权威执行，目录投影如实反映（unavailable/expired）。
