# PLAN — GOAL-20261130-02-GENERATED-FILES

任务：AI 生成文件管理、成果目录生命周期与可靠下载。基线 316d8d1590（2026-11-30）。

## 架构决策（关键事实驱动）

### D1 统一文件身份（WP1）
- **不新建权威 registry**：以既有权威（artifact ref / report id / delivery job+member / project artifact id）为身份锚，新增**投影服务** `app/services/generated_files/`（catalogue.py 投影 + evidence.py 物化证明 + lifecycle.py 状态）。
- 稳定 File ID：`{kind}:{authority_id}[:member]`，与 #2289 现有 id 格式**完全兼容**（delivery/export/report 三种现有 id 不变），新增 kind 时用显式前缀。generation 指纹 = sha256（有则）+ size + mtime/revision，未知 ≠ 空。
- `GeneratedFileItem` 只加可选字段（schema additive），旧客户端零漂移。

### D2 生命周期状态（WP2）
- 状态投影从既有权威推导（job status/receipt/artifact status/report status），**不建第二套状态机**。派生态：ready / failed / cancelled / expired / superseded / corrupt / unavailable / pending（生产中）。
- materialization evidence：异步按预算校验（存在性+size+hash 采样），缓存于内存 LRU + `.evidence` sidecar（复用 export_storage sidecar 模式）；列表响应**不做逐文件全量 hash**。
- 分页：服务端 cursor（created_at+id 复合 key）稳定排序；会话范围端点扩展分页/过滤参数（additive，缺省行为不变）。

### D3 下载票据（WP3 核心）
已验证事实：Starlette 1.10 FileResponse 自带 Accept-Ranges/ETag/If-Range/206/416（export 与 delivery 下载已用 FileResponse → 服务端 Range 免费获得）；owner_token 走 `X-Session-Token` header → **匿名/原生导航无法携带**；export 已有 session-principal signed URL（sign_path ttl 3600）先例。
- **统一票据**：本线新增 `GET /api/v1/files/download-ticket`（POST）→ 对单个 file ref 签发短时 HMAC 票据（复用 `app/core/signing.py` 域分离新标签 `webgis:download-ticket:v1`；绑定 kind+authority id+owner binding（user_id 或 owner_token digest）+exp，默认 10 分钟）。
- 新端点 `GET /api/v1/files/download/{ticket}`：验签 → 复用各权威 resolver 授权复检 → FileResponse 流式（继承 Range/206/416/ETag）。票据单资源、不扩散目录授权、日志不落 sig。
- 前端 `authenticated-download.ts` 增加流式分支：`size_bytes > threshold`（默认 32MB，可配）→ 取票据 → 原生 `<a href>` 导航（浏览器接管进度/续传）；小文件保持 Blob 路径。旧 Blob 分支保留兼容。
- 不把 bearer/access token 放 query；票据 URL 不入 llm 上下文；404 语义不泄漏存在性。

### D4 批量收取（WP4）
- 复用既有 job 机制（优先查证 durable job runtime 是否可挂轻量 job；否则 bounded 同步打包 ≤N 文件 ≤M 字节帽，走 ZIP store 模式不二次压缩）。
- ZIP 成员逐个经 resolver 授权；manifest（文件 ID/大小/sha256/来源）入包；独立读回验证。禁止把已压缩格式无脑二次压缩（store method）。
- Agent 工具族（refs-only）：`list_generated_files_tool` / `get_generated_file_tool` / `request_batch_collection_tool`（tier=2，side_effect 分层，返回 typed receipt，不返回 signed URL/磁盘路径）。

### D5 预览（WP4）
- 新端点按 media type 分支：PNG/JPEG inline（已有 CSP sandbox 头模式）、PDF inline、CSV/JSON 有界行/字节截断（typed `truncated` 标记）、SVG 仅当既有安全渲染路径存在才可预览否则仅下载、地理文件只读元数据（bbox/CRS/字段/样例，走既有 resolver，权限+预算）。未知格式仅下载。禁 HTML 注入（SVG 不入 DOM）。

### D6 项目成果中心（WP4）
- 项目范围端点：复用 ProjectArtifact 权限（membership）聚合项目内可交付文件；前端在既有项目 UI 挂成果目录入口（additive）。

## 实施顺序（每步有测试先行）

1. **WP1a** schema additive + `generated_files/identity.py`（File ID/投影 dataclass）+ 现有三类 producer 接入投影（session_generated_files.py 重构为薄壳，保持函数签名与响应兼容）→ 单测。
2. **WP1b** producer 普查补全（georeferencing/atlas/project-exchange/消息链接/local-only），typed disclosure。
3. **WP2** lifecycle.py 状态投影 + evidence 校验 + cursor 分页 + SSE/轮询接线（复用既有）。
4. **WP3** 票据端点 + 前端流式分支 + 下载端点审计（HEAD/Range/Content-Disposition/编码）。
5. **WP4** 批量收取 + 预览 + Agent 工具 + 项目范围。
6. **WP5** J1-J4 旅程（真实服务）。
7. **WP6** 性能（10/1k/10k synthetic）+ 兼容 + 运维文档。

## 风险与边界

- migration：若需持久 lifecycle 元数据表才建；优先内存/投影（多数状态可从权威推导）。ADR 编号先查最新（#2304 用了 ADR-0312 → 本线从 0313 起，实施时复检）。
- 与线 01/03/04/05 的共享文件：`app/tools/__init__.py`、`app/main.py`、i18n、OpenAPI 快照——append-only。
- 匿名会话票据与 owner rotate：复用 `terrain_owner_binding` 的 digest 绑定先例。
