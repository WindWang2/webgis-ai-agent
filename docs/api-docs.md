# WebGIS AI Agent API 参考

后端 FastAPI 服务的 HTTP/SSE/WebSocket 接口参考，按资源分组；端点与字段均对齐 `app/api/routes/` 下的实现。

> **版本**: v0.1.4 · **状态**: 活文档 · **最后更新**: 2026-11-06

## 目录

- [概述与通用约定](#概述与通用约定)
- [认证 Auth](#认证-auth)
- [对话 Chat（SSE 流式）](#对话-chatsse-流式)
- [统一任务中心 /tasks/jobs（ADR-0052）](#统一任务中心-tasksjobsadr-0052)
- [内存任务与 Celery 任务 /tasks](#内存任务与-celery-任务-tasks)
- [图层数据零拷贝提取 /layers](#图层数据零拷贝提取-layers)
- [栅格图片 /sessions/{sid}/raster](#栅格图片-sessionssidraster)
- [探索引擎 /explorer](#探索引擎-explorer)
- [数据上传 /upload](#数据上传-upload)
- [报告 /reports](#报告-reports)
- [地图导出 /export](#地图导出-export)
- [制图模板 /templates](#制图模板-templates)
- [知识库 /knowledge（RAG）](#知识库-knowledgerag)
- [项目工作区 /projects](#项目工作区-projects)
- [数据织网 /data-fabric](#数据织网-data-fabric)
- [系统配置 /config](#系统配置-config)
- [静态文件 /static](#静态文件-static)
- [性能遥测 /metrics](#性能遥测-metrics)
- [Pi 工具回调 /pi-tools](#pi-工具回调-pi-tools)
- [SSE 事件目录](#sse-事件目录)
- [WebSocket /ws](#websocket-ws)
- [健康与监控](#健康与监控)
- [附录：地图指令目录契约](#附录地图指令目录契约)

## 概述与通用约定

- **前缀**：主要业务 API 挂载在 `/api/v1` 下；另有 `/api/v2` 接口、根级 `/healthz` / `/health`、Prometheus `/metrics` 与 Pi 工具回调 `/pi-tools`（见 `app/main.py`）。
- **服务端口**：uvicorn 默认 `8000`；生产镜像内同容器还运行 Next.js standalone（端口 `3000`），由 nginx 分流 `/api/` 与 `/`。
- **交互式文档**：非生产环境（`ENV != production`）启动后，Swagger UI 在 `/docs`、ReDoc 在 `/redoc`。生产环境关闭这两个端点。字段级 schema 以 OpenAPI 为准，本文只覆盖关键语义。
- **认证**（两级）：
  - **JWT**：`Authorization: Bearer <access_token>`。access token 30 分钟、refresh token 7 天；payload 携带 `ver` claim 与 `User.token_version` 绑定，logout 后旧 token 立即失效。
  - **匿名会话**：新建匿名会话时后端铸造 `owner_token`，客户端通过 `X-Session-Token` 请求头回传。匿名数据（会话、ref 数据、上传）按 owner_token 分桶隔离；归属失败的状态码以各资源契约为准（会话归属校验为 404，ref 提取的 `PermissionDenied` 为 403）。
- **错误格式**（`app/core/exception.py`，ADR-0138）：
  1. `HTTPException` 与请求校验错误默认返回统一信封 `{code, success: false, message, data}`；HTTP 异常的结构化 detail 放入 `data`，校验错误使用 422。v1 可经 `LEGACY_DETAIL_ENVELOPE=true` 或请求头 `X-Error-Envelope: detail` 回退 `{"detail": ...}`；v2 不支持此回退。
  2. 未捕获异常也使用统一信封，并附 `category / retryable` 等分类字段；仅 `settings.DEBUG` 开启时附带 `error_type / traceback` 等诊断，不能仅凭非生产环境推断。部分资源（knowledge、reports 等）正常响应也使用 `ApiResponse` 信封 `{code, success, message, data}`。
- **限流**（Redis 后端、内存兜底）：
  - 全局：每客户端 IP 240 次 / 60 秒（`app/main.py` `RateLimitMiddleware(max_requests=240, window_seconds=60)`；`/docs`、`/redoc`、`/openapi.json` 豁免），超限 429。V9 前文档误载 60 次。
  - 登录失败：每 IP 5 次 / 5 分钟；注册：每 IP 5 次 / 小时；refresh：每用户 30 次 / 5 分钟；WebSocket 连接：每 IP 5 次 / 60 秒。
- **CORS**：允许的请求头包含 `Authorization`、`Content-Type`、`X-Session-Token`；来源由 `CORS_ORIGINS` 配置（JSON 数组格式）。

## 认证 Auth

注册默认关闭（`ALLOW_PUBLIC_REGISTER` 未设为 `true` 时返回 503）；生产用 `manage.py create-admin` CLI 建号。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/auth/register` | 无 | 注册并返回 token 对（默认 503 关闭；开放时每 IP 5 次/小时） |
| POST | `/api/v1/auth/login` | 无 | 用户名或邮箱 + 密码；返回 access + refresh token |
| POST | `/api/v1/auth/refresh` | 无 | 用 refresh token 换新 token 对（拒绝 access token 冒用；校验 `ver`） |
| POST | `/api/v1/auth/logout` | Bearer | bump `token_version`，该用户全部旧 token 失效（logout-everywhere 语义） |
| GET | `/api/v1/auth/me` | Bearer | 当前用户信息（实时校验 token 版本） |

登录请求体与响应示例：

```json
// POST /api/v1/auth/login
{"identifier": "admin", "password": "********"}

// 200
{
  "access_token": "eyJhbGciOi...",
  "refresh_token": "eyJhbGciOi...",
  "token_type": "bearer",
  "expires_in": 1800,
  "user": {"id": "...", "username": "admin", "email": "...", "full_name": null, "role": "admin"}
}
```

## 对话 Chat（SSE 流式）

### 会话与地图状态

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/chat/sessions` | optional | 当前用户会话列表（匿名返回空）；`limit`（默认 50，≤200）+ `offset` 分页 |
| GET | `/api/v1/chat/sessions/{session_id}` | optional（校验归属） | 会话详情含 user/assistant 消息 |
| DELETE | `/api/v1/chat/sessions/{session_id}` | optional（校验归属） | 删除会话（DB + 会话缓存 + 盘上 mapspec/raster 状态，并 abort Pi 子进程在途 turn） |
| GET | `/api/v1/chat/sessions/{session_id}/map-state` | optional（校验归属） | 读取持久化地图状态（viewport / layers / base_layer） |
| POST | `/api/v1/chat/sessions/{session_id}/map-state` | optional（校验归属） | 推送地图状态，成功 204 |
| POST | `/api/v1/chat/sessions/{session_id}/cartographic-observation` | optional（校验归属） | 上报制图运行时观测证据（MapSpec 对账后触发，载荷上限 256KB） |
| POST | `/api/v1/chat/sessions/{session_id}/map-action-ack` | optional（校验归属） | 地图动作终态 ACK（按 `action_id` 幂等，每会话上限 200 条） |
| GET | `/api/v1/chat/skills` | optional | 列出可用 `.md` 技能（仅 name/description 元数据） |
| GET | `/api/v1/chat/tools` | required | 列出全部工具 schema（含 tier-3 参数，需认证） |
| POST | `/api/v1/chat/tools/execute` | admin | 直接执行单个工具；tier-3 危险工具需 `confirm_destructive: true` |

### 流式 / 非流式对话

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/chat/stream` | optional | SSE 流式对话（核心交互入口，见下） |
| POST | `/api/v1/chat/completions` | optional | 非流式对话，返回 `ChatResponse{session_id, content}` |

`ChatRequest` 请求体（两端点共用）：

```json
{
  "message": "分析北京五环内的公园分布",
  "session_id": "可选；省略时由服务端创建",
  "map_state": {"可选：当前视角/图层级快照"},
  "skill_name": "可选：激活的技能名",
  "project_id": "可选：关联项目工作区"
}
```

`/chat/stream` 响应为 `text/event-stream`（响应头含 `Cache-Control: no-cache`、`X-Accel-Buffering: no`）。事件目录见[下文](#sse-事件目录)。**断线续传（DUP-1）**：每个事件携带单调递增的 SSE `id:`；客户端重连时以 `Last-Event-ID` 请求头或 `last_event_id` 查询参数带回最后收到的 id，服务端重放该 turn 缓冲的缺失事件后终止（不重新执行 prompt）。

请求示例：

```bash
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"message": "上海人口热力图", "session_id": "my-session"}'
```

流式输出示意（节选）：

```text
event: session
data: {"session_id": "my-session", "owner_token": "…仅新建会话时下发一次…"}

event: token
id: 1
data: {"content": "正在", "is_reasoning": false, "session_id": "my-session"}

event: tool_call
id: 2
data: {"name": "webgis_map_intent", "arguments": {"query": "上海人口热力图"}, "session_id": "my-session"}

event: done
id: 7
data: {"session_id": "my-session"}
```

## 统一任务中心 /tasks/jobs（ADR-0052）

durable GIS job（数据库行）与内存 agent task（`task-xxxx` id）的**统一视图**：同一列表、同一 `JobView` 形状，浏览器刷新 / API 重启后任务中心仍可恢复。路由文件 `app/api/routes/jobs.py`；该 router 必须先于 `/tasks/{task_id}` 注册（否则字面量 `jobs` 会被当成 task_id）。

**归属证明**（三条链任一命中）：已认证 user_id / 匿名 owner_token（`X-Session-Token`）/ 已验证归属的 `session_id` 查询参数。三者皆无则看不到任何 job；不存在与无权一律 404。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/tasks/jobs` | optional | 统一任务列表 |
| GET | `/api/v1/tasks/jobs/{job_id}` | optional | 查询单个 job；durable 数字 id 与 agent `task-xxxx` id 都接受 |
| DELETE | `/api/v1/tasks/jobs/{job_id}` | optional | 请求取消（幂等） |
| POST | `/api/v1/tasks/jobs/{job_id}/retry` | optional | 重试 failed/stale 的 durable job（agent task 重试语义是重发消息，返回 400） |

**GET /api/v1/tasks/jobs 查询参数**：

- `session_id`：按会话过滤；匿名调用方必须提供（否则无归属证明，返回空列表）。
- `active_only`（默认 false）：只返回未终结 job。
- `limit`（1–200，默认 50）。

响应（`JobListResponse`）：

```json
{
  "jobs": [
    {
      "id": "1042",
      "kind": "analysis",
      "name": "NDVI 分析 · chunk_0012.tif",
      "status": "running",
      "progress": 45,
      "message": "正在计算植被指数",
      "cancellable": true,
      "retryable": false,
      "active": true,
      "attempt": 1,
      "session_id": "my-session",
      "project_id": null,
      "agent_task_id": "task-1a2b3c4d",
      "agent_step_id": null,
      "background_job_ids": [],
      "error": null,
      "result_ref": null,
      "step_count": 0,
      "created_at": "2026-08-17T08:00:00+00:00",
      "started_at": "2026-08-17T08:00:01+00:00",
      "finished_at": null,
      "cancel_requested_at": null
    }
  ],
  "has_active": true,
  "poll_after_ms": 3000
}
```

语义要点（规范 §5/§17/§32/§35，实现见 `app/services/jobs/`）：

- `status` 取值：`pending | queued | running | cancelling | completed | failed | cancelled | stale`。
- `error` 是单行脱敏摘要（首行截断 500 字符），**绝不**包含 traceback、worker 内部信息或用户原文。
- `has_active` 基于全量归属范围计算（不被 limit 截断影响）；`poll_after_ms=3000` 表示建议继续轮询，`null` 表示停止。
- 取消是两段式：先把 `cancel_requested_at` 落库（进程重启不丢），再点燃本进程取消 token；跨进程 worker 靠 DB 探针感知。重复取消返回 200 且 `cancel_requested=false`；终态 job 取消是 no-op。
- 重试创建**新 attempt**（`attempt` 递增），保留首次失败的 `error_trace` 证据；被取消的 job 永不重试。

## 内存任务与 Celery 任务 /tasks

旧任务端点（expand-contract 中保留的 contract 侧），与 `/tasks/jobs` 并存、语义不变。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/tasks/{task_id}` | required | 内存 agent task 状态与步骤详情（校验归属） |
| GET | `/api/v1/tasks` | required | 按 `session_id`（必填）列任务，校验归属 |
| DELETE | `/api/v1/tasks/{task_id}` | required | 取消 agent task，并级联取消该 turn 派生的 durable job |
| GET | `/api/v1/tasks/status/{task_id}` | required | Celery 原生任务状态；存在 durable 行时补充 `job_id / durable_status / progress` |
| DELETE | `/api/v1/tasks/status/{task_id}` | required | 撤销 Celery 任务（先协作取消、落库，再 revoke 兜底） |

注意：`GET /api/v1/tasks/{task_id}` 与 `/tasks/jobs` 的路由顺序由 main.py 注册顺序保证，`jobs` 不会被误当作 task_id。

## 图层数据零拷贝提取 /layers

Agent 工具产生的大 GeoJSON / 栅格数据不随聊天响应下发，而是存入会话存储并返回 `ref_id` 游标，前端按需提货（Fetch-on-Demand）。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/layers/data/{ref_id}` | optional（会话归属） | 提取 ref 数据原始 JSON payload |
| GET | `/api/v1/layers/data/{ref_id}/tiles/{z}/{x}/{y}.mvt` | optional（会话归属） | 矢量 MVT 瓦片（z 0–20；gzip + ETag，支持 If-None-Match 304） |
| GET | `/api/v1/layers/data/{ref_id}/raster-tiles/{z}/{x}/{y}.png` | optional（会话归属） | 栅格 XYZ PNG 瓦片 |
| GET | `/api/v1/layers/descriptor/{ref_id}` | optional（会话归属） | 轻量元数据（feature_count / geometry_types / bbox / mvt_capable / estimated_bytes） |
| GET | `/api/v1/layer-types` | 无 | 图层与分析类型枚举 |

公共约定：`session_id` 为必填 query（8–128 字符）；匿名会话用 `X-Session-Token` 头证明归属；`ref_id` 也接受已注册的别名。鉴权失败 403（PermissionDenied）、数据不存在或已逐出 404。`descriptor` 端点读取 store 时预计算的元数据（O(1)），不回读全量 payload。

请求示例：

```bash
curl "http://localhost:8000/api/v1/layers/data/ref:data-1a2b3c4d?session_id=my-session" \
  -H "X-Session-Token: $OWNER_TOKEN"
```

### 浏览器原生请求的凭据契约（瓦片 / 下载 / 图片）

浏览器原生请求（MapLibre 瓦片拉取、`<a>` 下载、`<img>`/`<iframe>` 嵌入）**无法携带请求头**，而这些端点只做 header 鉴权（`Authorization: Bearer` 或 `X-Session-Token`）。前端已统一解决，API 直连消费者需遵守同一契约：

- **MVT/栅格瓦片**：前端经 MapLibre `transformRequest` 对 first-party 请求注入与 `apiFetch` 相同的凭据（逐请求读取最新 token）。
- **导出/报告下载与聊天内嵌图片**：一律走认证 blob 传输层（`apiFetchBlob`，401 自动 refresh + Content-Disposition 文件名），不使用裸 `<a href>`。
- **匿名会话图片类 URL**：可附 `?token=<owner_token>`（如 `/sessions/{sid}/raster/{id}.png`；仅限图片类资源，owner_token 不进入聊天文本）。

## 栅格图片 /sessions/{sid}/raster

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/sessions/{session_id}/raster/{raster_id}.png` | optional（会话归属） | 提供 MapSpec `type:"raster"` 源的渲染 PNG |

MapLibre `image` source 无法携带请求头，因此除 `X-Session-Token` 外还接受 `?token=<owner_token>` 查询参数兜底。`session_id` / `raster_id` 校验为纯标识符字符集（防路径穿越）。

## 探索引擎 /explorer

深度探索链：意图 → 发现 → 抓取 → 解析 → 验证 → 地理编码。Agent 工具 `deep_explore` 内部走同一链路。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/explorer/start` | **required** | 启动探索链；body `{query, session_id?, expected_data_type="poi_list", source_hint=[], auto_threshold=0.7}` |
| GET | `/api/v1/explorer/status/{task_id}` | required | 链状态 `{task_id, status, progress, result?}`（属主校验跨重启持久） |
| POST | `/api/v1/explorer/abort/{task_id}` | required | 中止链（撤销全部阶段任务，重启后仍有效） |
| GET | `/api/v1/explorer/stream/{task_id}` | required | 独立 SSE 进度流（`explorer_progress` 事件 + `heartbeat`） |

登录会话可经独立流获取进度；匿名会话没有属主，进度由聊天流桥接（`explorer_progress` 终态事件显式发出，流不会悬挂）。带 `session_id` 启动时校验归属（防消耗他人配额）。

## 数据上传 /upload

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/upload` | required | multipart 上传 GIS 文件 |
| GET | `/api/v1/uploads` | required | 按 `session_id`（必填）列上传记录 |
| GET | `/api/v1/uploads/{upload_id}` | required | 单条记录详情（校验归属） |
| GET | `/api/v1/uploads/{upload_id}/geojson` | required | 取矢量 GeoJSON（≤50MB，超出提示走 `/layers/data/{ref_id}`） |
| DELETE | `/api/v1/uploads/{upload_id}` | required | 删除记录与关联文件（校验归属） |

上传格式与限额：矢量 `.geojson / .json / .shp(zip) / .kml / .gpkg / .csv(含经纬度列)` ≤ **50MB**；栅格 `.tif / .tiff` ≤ **200MB**。请求为 `multipart/form-data`：`files`（当前处理第一个）、可选 `session_id` 表单域；匿名归属用 `X-Session-Token`。解析在 worker 线程执行，响应含 `upload_id / original_name / format / crs / geometry_type / feature_count / bbox / file_size`。

## 报告 /reports

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/reports` | required | 从会话历史生成报告；body `{session_id, format: pdf|html|markdown, title?}`（会话归属校验） |
| GET | `/api/v1/reports` | required | 列出报告；`session_id` 必填（否则拒绝，防跨租户泄漏） |
| GET | `/api/v1/reports/{report_id}` | required | 报告详情（经 session 归属链校验） |
| GET | `/api/v1/reports/{report_id}/download` | required | 下载报告文件 |
| POST | `/api/v1/reports/{report_id}/share` | required | 生成分享码 |
| GET | `/api/v1/reports/shared/{share_code}` | 无 | 分享码查报告信息（校验过期） |
| GET | `/api/v1/reports/shared/{share_code}/view` | 无 | 分享码查看/下载文件（html 内联渲染，其余 FileResponse） |

正常与失败响应均走 `ApiResponse` 信封。

## 地图导出 /export

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/export` | required | 接收前端 Canvas 合成 PNG 并持久化，返回下载链接 |
| POST | `/api/v1/export/pdf` | required | 合成 A4 横向 PDF（reportlab 渲染在 worker 线程执行） |
| POST | `/api/v1/export/geojson` | required | 持久化 GeoJSON 为可下载文件 |
| GET | `/api/v1/export/download/{filename}` | required | 下载导出产物（校验文件所有权） |

## 制图模板 /templates

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/api/v1/templates` | optional | 模板列表（basemap / symbology / layout / thematic 四类） |
| GET | `/api/v1/templates/{template_id}` | optional | 模板详情（含 payload） |
| POST | `/api/v1/templates` | optional | 另存为新模板（Save as Template，201） |
| DELETE | `/api/v1/templates/{template_id}` | optional | 删除用户模板（内置模板不可删） |

## 知识库 /knowledge（RAG）

基于本地向量库（sentence-transformers + FAISS）的文档管理与检索，按 user/org 隔离。

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/api/v1/knowledge/documents` | required | 上传文档并做向量嵌入；body `{title, content, file_type="text"}` |
| GET | `/api/v1/knowledge/documents` | required | 文档列表；`limit`（1–100，默认 50）/ `offset` |
| GET | `/api/v1/knowledge/search` | required | 语义搜索；`q` 必填、`top_k`（1–20，默认 5）、可选 `document_id` |
| DELETE | `/api/v1/knowledge/document/{document_id}` | required | 删除文档（仅限本人/本组织） |
| POST | `/api/v1/knowledge/retrieve-context` | required | 供对话引擎使用的上下文检索；body `{query, top_k=3, document_id?}` |

## 项目工作区 /projects

项目 / 数据集 / 工作流 / 产物 / 血缘的 CRUD 与执行（路由文件 `app/api/routes/project.py`，分页统一 `Page[T]`）。

| 方法 | 路径 | 说明 |
|------|-----|-----|
| POST | `/api/v1/projects` | 创建项目（201） |
| GET | `/api/v1/projects` | 项目分页列表 |
| GET / PUT | `/api/v1/projects/{project_id}` | 项目详情 / 更新 |
| POST / GET | `/api/v1/projects/{project_id}/datasets` | 添加 / 列出数据集 |
| DELETE | `/api/v1/projects/{project_id}/datasets/{dataset_id}` | 移除数据集（软删除，保留血缘可解析） |
| GET | `/api/v1/projects/{project_id}/artifacts` | 产物分页列表 |
| POST / GET | `/api/v1/projects/{project_id}/workflows` | 创建 / 列出工作流 |
| GET | `/api/v1/projects/{project_id}/workflows/{workflow_id}/revisions` | 工作流不可变修订列表 |
| GET | `/api/v1/projects/{project_id}/workflows/{workflow_id}/revisions/{revision_id}` | 单个修订详情 |
| POST | `/api/v1/projects/{project_id}/workflows/{workflow_id}/run` | 触发工作流执行 |
| GET | `/api/v1/projects/{project_id}/runs` | 运行历史分页 |
| GET | `/api/v1/projects/{project_id}/runs/{run_id}` | 运行详情 |
| POST | `/api/v1/projects/{project_id}/runs/compare` | 对比两次运行 |
| POST | `/api/v1/projects/{project_id}/runs/{run_id}/replay` | 重放运行 |
| POST | `/api/v1/projects/{project_id}/runs/{run_id}/resume` | 断点续跑（对比输入指纹检测过期） |
| POST | `/api/v1/projects/{project_id}/quality-audit` | 数据质量审计 |
| POST | `/api/v1/projects/{project_id}/repair` | 数据修复 |
| GET | `/api/v1/projects/artifacts/{artifact_id}/lineage` | 产物血缘追溯 |

## 数据织网 /data-fabric

外部空间数据源的注册、编目、查询与按需物化（路由文件 `app/api/routes/data_fabric.py`；数据源按 org/owner 租户隔离，匿名仅见无主全局源）。

| 方法 | 路径 | 说明 |
|------|-----|-----|
| POST / GET | `/api/v1/data-fabric/sources` | 注册 / 列出数据源 |
| GET / DELETE | `/api/v1/data-fabric/sources/{source_id}` | 数据源详情 / 删除 |
| POST | `/api/v1/data-fabric/sources/{source_id}/probe` | 探测连通性与能力 |
| POST | `/api/v1/data-fabric/sources/{source_id}/sync` | 同步目录到 spatial catalog |
| GET | `/api/v1/data-fabric/catalog` | 目录项检索（bbox / 类型 / 关键词过滤） |
| GET | `/api/v1/data-fabric/catalog/{item_id}` | 目录项详情 |
| GET | `/api/v1/data-fabric/catalog/{item_id}/descriptor` | 轻量元数据描述符 |
| GET | `/api/v1/data-fabric/catalog/{item_id}/preview` | 小样本预览 |
| POST | `/api/v1/data-fabric/catalog/{item_id}/query` | 服务端过滤查询（结果超限 413 并附缩减提示） |
| POST | `/api/v1/data-fabric/materialize` | 物化目录项到会话存储并返回 `ref_id`（需认证；store 不可用时 503） |

## 系统配置 /config

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET / POST | `/api/v1/config/llm` | admin | 读取 / 更新 LLM 配置；生产环境拒绝更新（403），非生产改 `base_url` 会重跑 SSRF 校验 |
| POST | `/api/v1/config/llm/test` | admin | LLM 连通性测试 |
| POST | `/api/v1/config/rag/test` | admin | 知识库连通性测试 |
| GET | `/api/v1/config/skills` | admin | 列出已加载技能 |
| POST | `/api/v1/config/skills/upload` | admin | 生产环境或未启用 `ALLOW_RUNTIME_SKILL_UPLOAD` 时返回 403；允许上传时还需新技能文件名、可写完整性锁与 AST 校验 |
| POST | `/api/v1/config/skills/refresh` | admin | 热重载技能；生产环境返回 403 |

## 静态文件 /static

| 方法 | 路径 | 说明 |
|------|-----|-----|
| GET | `/api/v1/static/{file_path:path}` | DATA_DIR 下文件的受控下发 |

三条放行通道（任一）：`public/` 前缀白名单、**admin** JWT（普通用户 Bearer 不放行任意私有文件）、HMAC 签名 URL（`?sig=&exp=`）。其余一律 404（不暴露存在性）；路径穿越 / 隐藏文件直接 400。

## 性能遥测 /metrics

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| GET | `/metrics`（**无 /api/v1 前缀**） | 默认需 `Authorization: Bearer <METRICS_TOKEN>` | Prometheus 抓取端点（`http_requests_total`、`http_request_duration_seconds` 等；不进 OpenAPI schema） |
| GET | `/api/v1/metrics/digest` | admin | 工具调用指标、空间分析缓存、Pi harness 遥测摘要 |

`/metrics` 默认启用应用层鉴权：服务端未配置 `METRICS_TOKEN`，或请求缺少/携带错误的 Bearer token，均返回 401。代码仅在显式设置 `METRICS_AUTH_DISABLED=true`（也接受 `1` / `yes`）时跳过该鉴权。网络层隔离是额外的部署防护，不能代替默认 token 要求。

## Pi 工具回调 /pi-tools

| 方法 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| POST | `/pi-tools/execute`（**无 /api/v1 前缀**） | `X-Pi-Bridge-Secret` 共享密钥 | Pi agent 子进程代为执行 GIS 工具的 HTTP 回调 |

密钥来自 `WEBGIS_BRIDGE_SECRET` 环境变量（或 DATA_DIR 下共享 secret 文件，多 worker 一致）；`hmac.compare_digest` 防时序侧信道。请求还须携带有效 turn token（一次性的 turn 上下文能力令牌），过期/非活跃 turn 返回 401/409。**该端点不面向公网消费方。**

## SSE 事件目录

`/chat/stream`（以及被桥接的 explorer 进度）的事件命名与载荷。事件格式由 `app/utils/sse.py::sse_event` 生成：`event: <type>\n[id: <n>\n]data: <json>\n\n`。

### 流程与结构事件

| 事件名 | 载荷要点 | 说明 |
|--------|---------|-----|
| `session` | `{session_id, owner_token}` | Pi 路径新建会话时下发一次（仅当该会话铸造了 owner_token 时才发） |
| `token` | `{content, is_reasoning, session_id}` | 流式文本增量；`is_reasoning=true` 为思维链 |
| `content` | `{content, session_id}` | Pi 路径的正文增量（不带 reasoning 标记） |
| `tool_call` | `{name, arguments, session_id}` | Agent 发起工具调用 |
| `task_start` | `{task_id, …}` | 内存任务总线开启 |
| `step_start` | `{step_id, tool, …}` | 算子/步骤开始 |
| `step_result` | `{result, has_geojson, …}` | 步骤成功（大结果以 ref_id 引用） |
| `step_error` | `{error, …}` | 步骤失败 |
| `step_cancelled` | `{…}` | 步骤被取消 |
| `tool_result` | `{…}` | 工具执行结果回执 |
| `task_complete` | `{summary, …}` | 任务链完成（终态） |
| `task_error` | `{task_id, error, …}` | 任务异常（终态） |
| `task_cancelled` | `{task_id, …}` | 任务被取消（终态） |
| `done` | `{session_id, resumed?}` | 流结束（终态；resume 重放结束时带 `resumed: true`） |
| `error` | `{error, …}` | 流级错误（终态） |
| `keep_alive` | `{message: "ping"}` 或透传进度 | 长耗时工具执行期间的显式心跳事件 |

### Plan-First 模式事件

| 事件名 | 载荷 | 说明 |
|--------|------|-----|
| `plan_ready` | `{session_id, task_id, intent, domains, steps[]}` | 生成执行计划 |
| `plan_step_done` | `{session_id, task_id, step_n}` | 计划步骤完成 |
| `plan_finalized` | `{session_id, task_id, skipped[]}` | 计划终态（含被跳过步骤） |

### SessionPlan 事件（Pi 路径，仅流式）

Pi host 的计划真相是 SessionPlan 信封（ADR-0076）。三个事件名**只在流式 `/chat/stream` 上、每个工具执行后**发射；`plan_ready`/`plan_step_done`/`plan_finalized` 这三个 CanonicalPlan 名字在 Pi 路径**永不出现**（非流式消费者请直接读 SessionStore 的 `session-plan` 别名）。

| 事件名 | 载荷 | 说明 |
|--------|------|-----|
| `session_plan_updated` | `{session_id, envelope_id, plan_id, recipe_id, query, replaced}` | GIS 章节写入/替换（新目标为 supersede + 新信封） |
| `session_plan_progress` | `{session_id, envelope_id, capability, status, bound_ref}` | 能力完成/置空（能力形状，非工具步骤） |
| `session_plan_superseded` | `{session_id, old_envelope_id, envelope_id, previous_query, query}` | 用户目标变更，旧信封归档 |

### 探索引擎事件

| 事件名 | 载荷 | 说明 |
|--------|------|-----|
| `explorer_progress` | `{task_id, stage, progress, message, …}` | 探索链各阶段进度与终态（登录会话亦可经 `/explorer/stream/{task_id}` 独立流获取） |
| `heartbeat` | `{ts}` | explorer 独立流的周期心跳 |

### 传输细节

- **心跳**：Agent 后台调用 Celery 长计算时，SSE 网关周期性推送 `keep_alive` 事件或 SSE 注释行（`: keep-alive`）；前端解析流时需跳过纯注释行。
- **事件 id 与断线续传**：`/chat/stream` 的事件带每 turn 单调递增的 `id:`；重连以 `Last-Event-ID` 头或 `last_event_id` query 恢复（见上文）。
- **批处理**：高频事件（token/content）经 SSEBatcher 合并下发（约 32 条或 80ms 窗口）；终态事件（`done / task_complete / task_error / task_cancelled`）总是立即 flush。
- **nginx**：生产反代对 `/api/v1/chat/stream` 与 `/api/v1/explorer/stream/` 关闭 `proxy_buffering` 并拉长读超时（3600s）。

## WebSocket /ws

| 协议 | 路径 | 认证 | 说明 |
|------|-----|------|-----|
| WS | `/api/v1/ws/{session_id}` | **必须 access token + 会话归属** | 双向实时感知通道 |

连接建立：校验 token（拒绝 refresh token 冒用）与 session 归属；每 IP 连接限速 5 次/60 秒。失败关闭码：`4001`（token 缺失/无效/类型错误、账号或所属组织已停用）、`4029`（限流）。

**token 传递方式**（access token 不得出现在 URL query —— 会随请求行进入代理/网关的访问日志）：

1. 子协议（推荐，浏览器可用）：`new WebSocket(url, ["bearer", "<access_token>"])`，服务端回选 `Sec-WebSocket-Protocol: bearer`；
2. 首帧认证：以 `auth-frame-v1` 子协议握手，连接后 5 秒内首条消息发送 `{"type": "auth", "mode": "bearer", "token": "<access_token>"}`（格式见 `app/core/ws_handshake.py`）。

`?token=<access_token>` query 形式默认被拒绝（关闭码 `4001`）；仅在 `WS_QUERY_TOKEN_REJECT=false` 的部署上作为旧客户端的过渡兼容保留。

客户端 → 服务端感知事件（`app/services/ws_service.py::PERCEPTION_HANDLERS`）：

| 事件名 | 数据 | 说明 |
|--------|------|-----|
| `viewport_change` | `{center, zoom, bearing, pitch}` | 拖拽/缩放 |
| `layer_toggled` | `{layer_id, visible}` | 图层显隐 |
| `layer_opacity_changed` | `{layer_id, opacity}` | 透明度 |
| `layer_removed` | `{layer_id}` | 移除图层 |
| `base_layer_changed` | `{name}` | 底图切换 |
| `layers_changed` | `{layers: [...]}` | 图层列表更新 |
| `layers_reordered` | `{order: [...]}` | 图层排序 |
| `state_snapshot` | `{...full state}` | 完整状态快照 |
| `upload_completed` | `{original_name, feature_count, …}` | 上传完成 |
| `ping` | `{}` | 心跳；服务端回 `{"event": "pong"}` |

## 健康与监控

| 方法 | 路径 | 说明 |
|------|-----|-----|
| GET | `/api/v1/health` | 基本信息：`{status, timestamp, service, version, agent_runtime, pi_workers_alive, pi_vendor}`；`agent_runtime` 为 `"pi"`/`"chatengine"`，bridge 探测失败或无存活 worker 时如实报 `chatengine`；多 worker 的存活比例由 `pi_workers_alive` 披露，`pi_vendor` 披露已构建的 vendor 身份摘要（ADR-0282） |
| GET | `/api/v1/health/live` | liveness：仅确认进程可响应 `{status: "alive"}`；k8s livenessProbe / Docker HEALTHCHECK 使用，不检查依赖 |
| GET | `/api/v1/ready` | readiness：检查 **DB + Redis** 连通性；两项就绪时 200，任一不可用时 503；LLM/Celery 不在该端点的阻断条件内，body 仅 `{"ready": bool}`（不泄露内部依赖拓扑，SEC-11） |

部署矩阵对这三个端点的引用：Dockerfile.prod HEALTHCHECK 与 compose healthcheck 探 `/api/v1/health/live`（外加前端 :3000）；k8s 探针与 CI 部署后验证同样使用 live 端点。Prometheus 抓 `/metrics`（无前缀，见[性能遥测](#性能遥测-metrics)）。

## 附录：地图指令目录契约

后端通过 SSE `tool_result` / 工具结果下发的地图动作指令，必须存在于前端 `COMMAND_CATALOGUE`（`frontend/lib/map-commands/catalogue.ts`）；`catalogue-contract.test.ts` 强制扫描后端 `app/**/*.py` 的 command 字面量，新增指令需两侧同步落地。

当前目录中的指令（按域）：视角 `fly_to`、`zoom_to_bbox`、`set_map_view`；图层 `add_layer`、`add_raster_layer`、`remove_layer`、`reorder_layer`、`base_layer_change`、`layer_visibility_update`、`layer_style_update`、`apply_layer_filter`、`cartographic_runtime_repair`；热力/制图 `add_heatmap_raster`、`add_native_heatmap`、`create_thematic_map`；标注 `add_marker`、`draw_measurement`、`clear_annotations`；查询/导出 `query_features`、`export_map`。

指令参数 schema 以前端目录定义为单一事实源，此处不逐一展开。

<!-- BEGIN GENERATED:API-CATALOG -->

## 端点目录（自动生成）

> 本节由 `scripts/gen_api_docs.py` 从 `app.openapi()` 生成 ——
> **禁止手改**；漂移由 `tests/test_api_docs_drift.py` 在 CI 强制。

### 通用约定（生成自代码常数）

- 全局前缀：`/api/v1`（V8 前特性统一挂 v1；v2 见 ADR-0138）。
- 全局限流：每客户端 IP **240 次 / 60 秒**（`app/main.py` `RateLimitMiddleware(max_requests=240, window_seconds=60)`，`/docs`、`/redoc`、`/openapi.json` 豁免），超限 429。
- 登录失败：每 IP 100 次失败或 300 次尝试 / 5 分钟（R4 F183）；注册：每 IP 5 次 / 小时；refresh：每用户 30 次 / 5 分钟；WebSocket 连接：每 IP 5 次 / 60 秒。
- 错误信封：统一 `{code, success, message, data}`（含 `category`/`retryable` 分类附加字段）；过渡期回退见 ADR-0138（`LEGACY_DETAIL_ENVELOPE` / 请求头 `X-Error-Envelope: detail`）。

### Ops

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/healthz` | Healthz Root | LivenessResponse |
| `GET` | `/health` | Health Admin Root | SreStatusReport |

### 认证

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/auth/register` | Register | TokenResponse |
| `POST` | `/api/v1/auth/login` | Login | TokenResponse |
| `POST` | `/api/v1/auth/refresh` | Refresh | TokenResponse |
| `POST` | `/api/v1/auth/logout` | Logout | LogoutResponse |
| `GET` | `/api/v1/auth/me` | Me | MeResponse |

### 健康检查

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/health` | Health Check | HealthResponse |
| `GET` | `/api/v1/health/live` | Liveness Check | LivenessResponse |
| `GET` | `/api/v1/ready` | Readiness Check | ReadyResponse |
| `GET` | `/api/v1/status/detailed` | Sre Status Detailed | SreStatusReport |

### 系统

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/version` | Version | VersionResponse |

### 图层管理

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/layers/data/{ref_id}` | Get Session Layer Data | object |
| `GET` | `/api/v1/layers/data/{ref_id}/features` | Get Session Layer Features Page | SessionFeaturePageResponse |
| `GET` | `/api/v1/layers/data/{ref_id}/aggregate` | Get Session Layer Aggregate | SessionFeatureAggregateResponse |
| `GET` | `/api/v1/layers/data/{ref_id}/feature/{feature_id}` | Get Session Layer Feature | object |
| `GET` | `/api/v1/layers/data/{ref_id}/tiles/{z}/{x}/{y}.mvt` | Get Mvt Tile | object |
| `GET` | `/api/v1/layers/descriptor/{ref_id}` | Get Layer Descriptor | LayerDescriptorResponse |
| `GET` | `/api/v1/layers/data/{ref_id}/raster-tiles/{z}/{x}/{y}.png` | Get Raster Tile | object |
| `GET` | `/api/v1/layers/data/{ref_id}/terrain-tiles/{z}/{x}/{y}.png` | Get Terrain Tile | object |
| `GET` | `/api/v1/layers/data/{ref_id}/terrain-tiles.json` | Get Terrain Tilejson | object |
| `GET` | `/api/v1/layers/terrain-sources` | List Terrain Sources | MapResourceAvailabilitySummary |
| `GET` | `/api/v1/layer-types` | Get Layer Types | LayerTypesResponse |

### 栅格表达工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/raster-authoring/refs` | List Raster Refs | RasterRefsResponse |
| `GET` | `/api/v1/raster-authoring/descriptor/{ref_id}` | Descriptor | RasterDescriptorResponse |
| `POST` | `/api/v1/raster-authoring/probe` | Probe | RasterProbeResponse |
| `POST` | `/api/v1/raster-authoring/expression/preview` | Preview | RasterExpressionReceipt |
| `POST` | `/api/v1/raster-authoring/expression/commit` | Commit | RasterExpressionReceipt |
| `GET` | `/api/v1/raster-authoring/tiles/{ref_id}/{z}/{x}/{y}.png` | Styled Tile | object |
| `POST` | `/api/v1/raster-authoring/export` | Export Map | RasterExportResponse |

### 专题表达工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/thematic-authoring/sessions/{session_id}/layers/{layer_id}/inspect` | Inspect | ThematicInspectResponse |
| `POST` | `/api/v1/thematic-authoring/sessions/{session_id}/layers/{layer_id}/preview` | Preview | ThematicExpressionReceipt |
| `POST` | `/api/v1/thematic-authoring/sessions/{session_id}/layers/{layer_id}/commit` | Commit | ThematicExpressionReceipt |

### 数据关联工作台 G38

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/sources/describe` | Describe Source | DataJoinDescribeSourceResponse |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/plans` | Create Plan | DataJoinPlanView |
| `GET` | `/api/v1/data-join-authoring/sessions/{session_id}/plans` | List Plans | DataJoinPlanListResponse |
| `GET` | `/api/v1/data-join-authoring/sessions/{session_id}/plans/{plan_id}` | Get Plan | DataJoinPlanView |
| `PATCH` | `/api/v1/data-join-authoring/sessions/{session_id}/plans/{plan_id}` | Update Plan | DataJoinPlanView |
| `DELETE` | `/api/v1/data-join-authoring/sessions/{session_id}/plans/{plan_id}` | Archive Plan | DataJoinPlanView |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/plans/{plan_id}/preview` | Preview Plan | DataJoinPlanPreviewResponse |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/plans/{plan_id}/execute` | Execute Plan | DataJoinRunView |
| `GET` | `/api/v1/data-join-authoring/sessions/{session_id}/runs` | List Runs | DataJoinRunListResponse |
| `GET` | `/api/v1/data-join-authoring/sessions/{session_id}/runs/{run_id}` | Inspect Run | DataJoinRunView |
| `GET` | `/api/v1/data-join-authoring/sessions/{session_id}/runs/{run_id}/results` | Run Results | DataJoinRunResultsResponse |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/runs/{run_id}/cancel` | Cancel Run | DataJoinRunCancelResponse |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/runs/{run_id}/render-ref` | Render Ref | DataJoinRenderRefResponse |
| `POST` | `/api/v1/data-join-authoring/sessions/{session_id}/recover` | Recover | DataJoinRecoverResponse |

### 多源实体融合工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/sources/describe` | Describe Sources | FusionDescribeResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans` | Create Plan | FusionPlanView |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans` | List Plans | FusionPlanListResponse |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}` | Get Plan | FusionPlanView |
| `PUT` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}` | Update Plan | FusionPlanView |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/archive` | Archive Plan | FusionPlanView |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/preview` | Preview Plan | FusionPlanPreviewResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/execute` | Execute Plan | FusionRunView |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/runs` | List Runs | FusionRunListResponse |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}` | Inspect Run | FusionRunView |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}/cancel` | Cancel Run | FusionRunCancelResponse |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}/results` | Run Results | FusionRunResultsResponse |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}/review-queue` | Review Queue | FusionReviewQueueResponse |
| `GET` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/decisions` | List Decisions | FusionDecisionListResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/decisions` | Upsert Decision | FusionDecisionView |
| `DELETE` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/decisions` | Delete Decision | FusionDecisionListResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}/commit` | Commit Run | FusionRunView |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/runs/{run_id}/render-ref` | Render Ref | FusionRenderRefResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/plans/{plan_id}/refresh` | Refresh Plan | FusionRefreshResponse |
| `POST` | `/api/v1/data-fusion-authoring/sessions/{session_id}/recover` | Recover | FusionRecoverResponse |

### 任务数据供给工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/task-data-supply/coverage` | Compare Task Coverage | object |
| `POST` | `/api/v1/task-data-supply/plans` | Create Supply Plan | object |
| `GET` | `/api/v1/task-data-supply/plans` | List Supply Plans | object |
| `POST` | `/api/v1/task-data-supply/plans/{plan_id}/execute` | Execute Supply Plan | object |
| `GET` | `/api/v1/task-data-supply/plans/{plan_id}` | Get Supply Plan | object |
| `POST` | `/api/v1/task-data-supply/plans/{plan_id}/analysis-return` | Return Supply To Analysis | object |
| `POST` | `/api/v1/task-data-supply/plans/{plan_id}/cancel` | Cancel Supply Plan | object |

### 坐标操作工作台 G45

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/describe-source` | Describe Source | CoordinateOpsDescribeSourceResponse |
| `GET` | `/api/v1/coord-ops/crs/lookup` | Crs Lookup | CoordinateOpsCrsLookupResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/operations` | List Operations | CoordinateOpsListOperationsResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/plans` | Create Plan | CoordinateOperationPlanView |
| `GET` | `/api/v1/coord-ops/sessions/{session_id}/plans` | List Plans | CoordinateOperationPlanListResponse |
| `GET` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}` | Get Plan | CoordinateOperationPlanView |
| `PATCH` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}` | Update Plan | CoordinateOperationPlanView |
| `DELETE` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}` | Archive Plan | CoordinateOperationPlanArchiveResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}/lock` | Lock Plan | CoordinateOperationPlanView |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}/preview` | Preview Plan | CoordinateOperationPlanPreviewResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/plans/{plan_id}/execute` | Execute Plan | CoordinateOperationRunView |
| `GET` | `/api/v1/coord-ops/sessions/{session_id}/runs` | List Runs | CoordinateOperationRunListResponse |
| `GET` | `/api/v1/coord-ops/sessions/{session_id}/runs/{run_id}` | Inspect Run | CoordinateOperationRunView |
| `GET` | `/api/v1/coord-ops/sessions/{session_id}/runs/{run_id}/results` | Run Results | CoordinateOperationRunResultsResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/runs/{run_id}/cancel` | Cancel Run | CoordinateOperationRunCancelResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/runs/{run_id}/display-ref` | Display Ref | CoordinateOperationDisplayRefResponse |
| `POST` | `/api/v1/coord-ops/sessions/{session_id}/recover` | Recover | CoordinateOperationRecoverResponse |

### 制图符号资产工作台（G40）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/cartographic-assets` | List Catalog | CartographicAssetListResponse |
| `POST` | `/api/v1/cartographic-assets` | Create Asset | CartographicAssetCreateResponse |
| `GET` | `/api/v1/cartographic-assets/{asset_id}` | Asset Detail | CartographicAssetDetailResponse |
| `GET` | `/api/v1/cartographic-assets/{asset_id}/versions/{revision}/content` | Version Content | CartographicAssetContentResponse |
| `POST` | `/api/v1/cartographic-assets/{asset_id}/versions` | New Version | CartographicAssetVersionResponse |
| `POST` | `/api/v1/cartographic-assets/{asset_id}/versions/{revision}/publish` | Publish | CartographicAssetVersionResponse |
| `POST` | `/api/v1/cartographic-assets/{asset_id}/retire` | Retire | CartographicAssetRetireResponse |
| `POST` | `/api/v1/cartographic-assets/{asset_id}/restore/{revision}` | Restore | CartographicAssetVersionResponse |
| `DELETE` | `/api/v1/cartographic-assets/{asset_id}/versions/{revision}` | Delete Version | CartographicAssetDeleteVersionResponse |
| `GET` | `/api/v1/cartographic-assets/sessions/{session_id}/layers/{layer_id}/inspect` | Inspect Binding | SymbolBindingInspectResponse |
| `POST` | `/api/v1/cartographic-assets/sessions/{session_id}/layers/{layer_id}/preview` | Preview | SymbolBindingReceipt |
| `POST` | `/api/v1/cartographic-assets/sessions/{session_id}/layers/{layer_id}/apply` | Apply | SymbolBindingReceipt |
| `POST` | `/api/v1/cartographic-assets/sessions/{session_id}/layers/{layer_id}/unbind` | Unbind | SymbolBindingReceipt |

### 目标补全（G42）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/goal-repair/sessions/{session_id}/preview` | Preview Goal Repair | GoalRepairPreviewResponse |
| `POST` | `/api/v1/goal-repair/sessions/{session_id}/attempts` | Start Goal Repair | GoalRepairAttemptView |
| `GET` | `/api/v1/goal-repair/attempts/{attempt_id}` | Get Goal Repair Attempt | GoalRepairAttemptView |
| `POST` | `/api/v1/goal-repair/attempts/{attempt_id}/cancel` | Cancel Goal Repair | GoalRepairAttemptView |

### 纸面版式工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/print-layout/capabilities` | Capabilities | PrintLayoutCapabilitiesResponse |
| `GET` | `/api/v1/print-layout/inspect` | Inspect | PrintLayoutInspectResponse |
| `GET` | `/api/v1/print-layout/pages` | Pages | PrintLayoutPagesResponse |
| `POST` | `/api/v1/print-layout/propose` | Propose | PrintLayoutProposalReceipt |
| `POST` | `/api/v1/print-layout/apply` | Apply | PrintLayoutProposalReceipt |
| `POST` | `/api/v1/print-layout/preview` | Preview | PrintLayoutPreviewResponse |
| `POST` | `/api/v1/print-layout/export` | Export | PrintLayoutExportResponse |
| `POST` | `/api/v1/print-layout/author-context` | Publish Author Context | PrintLayoutAuthorContextPublishResponse |
| `DELETE` | `/api/v1/print-layout/author-context` | Clear Author Context | PrintLayoutAuthorContextClearResponse |
| `POST` | `/api/v1/print-layout/templates` | Templates | PrintLayoutProposalReceipt |

### 双变量与可靠性作者工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/bivariate-reliability/sessions/{session_id}/layers/{layer_id}/inspect` | Inspect | BivariateInspectResponse |
| `POST` | `/api/v1/bivariate-reliability/sessions/{session_id}/layers/{layer_id}/preview` | Preview | BivariateExpressionReceipt |
| `POST` | `/api/v1/bivariate-reliability/sessions/{session_id}/layers/{layer_id}/commit` | Commit | BivariateExpressionReceipt |

### 联合探索 G46

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/linked-exploration/inspect` | Inspect Source | object |
| `POST` | `/api/v1/linked-exploration/preview` | Preview Conditions | object |
| `POST` | `/api/v1/linked-exploration/plan-preview` | Preview Plan | object |
| `POST` | `/api/v1/linked-exploration/drill` | Drill Plan | object |
| `GET` | `/api/v1/linked-exploration/views` | List Views | object |
| `POST` | `/api/v1/linked-exploration/views` | Save View | object |
| `GET` | `/api/v1/linked-exploration/views/{view_id}` | Get View | object |
| `PATCH` | `/api/v1/linked-exploration/views/{view_id}` | Update View | object |
| `DELETE` | `/api/v1/linked-exploration/views/{view_id}` | Delete View | object |
| `POST` | `/api/v1/linked-exploration/views/{view_id}/open` | Open View | object |
| `POST` | `/api/v1/linked-exploration/views/{view_id}/apply` | Apply View | object |
| `POST` | `/api/v1/linked-exploration/export` | Export Exploration | object |

### Dorling 圆面积 cartogram 工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/cartogram/sessions/{session_id}/layers/{layer_id}/inspect` | Inspect | CartogramInspectResponse |
| `POST` | `/api/v1/cartogram/sessions/{session_id}/layers/{layer_id}/plan` | Plan | CartogramPlanReceipt |
| `POST` | `/api/v1/cartogram/sessions/{session_id}/layers/{layer_id}/run` | Run | CartogramPlanReceipt |
| `POST` | `/api/v1/cartogram/sessions/{session_id}/layers/{layer_id}/apply` | Apply | CartogramApplyReceipt |
| `GET` | `/api/v1/cartogram/sessions/{session_id}/jobs/{job_id}` | Job Status | CartogramJobStatusResponse |
| `GET` | `/api/v1/cartogram/sessions/{session_id}/layouts` | Layouts | CartogramLayoutListResponse |
| `GET` | `/api/v1/cartogram/sessions/{session_id}/layouts/{layout_ref}` | Layout Detail | CartogramLayoutDetailResponse |
| `GET` | `/api/v1/cartogram/sessions/{session_id}/layouts/{layout_ref}/export` | Layout Export | object |

### 地理锚定统计图符工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/diagram-symbols/sessions/{session_id}/layers/{layer_id}/inspect` | Inspect | DiagramSymbolInspectResponse |
| `POST` | `/api/v1/diagram-symbols/sessions/{session_id}/layers/{layer_id}/plan` | Plan | DiagramSymbolPlanResponse |
| `POST` | `/api/v1/diagram-symbols/sessions/{session_id}/layers/{layer_id}/apply` | Apply | DiagramSymbolApplyResponse |

### 方法实验工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/inspect` | Inspect Method Cards | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/plan` | Plan Experiment | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/run` | Run Experiment | object |
| `GET` | `/api/v1/method-experiment/sessions/{session_id}/status/{experiment_id}` | Experiment Status | object |
| `GET` | `/api/v1/method-experiment/sessions/{session_id}/compare/{experiment_id}` | Compare Experiment | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/adopt` | Adopt Experiment | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/prediction/plan` | Prediction Plan | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/prediction/execute` | Prediction Execute | object |
| `GET` | `/api/v1/method-experiment/sessions/{session_id}/prediction/status/{job_id}` | Prediction Status | object |
| `DELETE` | `/api/v1/method-experiment/sessions/{session_id}/prediction/job/{job_id}` | Prediction Cancel | object |
| `POST` | `/api/v1/method-experiment/sessions/{session_id}/prediction/compare` | Prediction Compare | object |

### 统计支撑转换工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/support-transform/sessions/{session_id}/inspect` | Inspect Support Layers | object |
| `POST` | `/api/v1/support-transform/sessions/{session_id}/plan` | Plan Support Transform | object |
| `POST` | `/api/v1/support-transform/sessions/{session_id}/execute` | Execute Support Transform | object |
| `POST` | `/api/v1/support-transform/sessions/{session_id}/compare` | Compare Support Transforms | object |

### 制图设计规范

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/design-specs` | List Design Specs | object |
| `POST` | `/api/v1/design-specs` | Create Design Spec | object |
| `GET` | `/api/v1/design-specs/{spec_id}` | Get Design Spec | object |
| `POST` | `/api/v1/design-specs/{spec_id}/versions` | Create Design Spec Version | object |
| `GET` | `/api/v1/design-specs/{spec_id}/versions/{version}` | Get Design Spec Version | object |
| `POST` | `/api/v1/design-specs/{spec_id}/versions/{version}/deprecate` | Deprecate Design Spec Version | object |
| `POST` | `/api/v1/design-specs/{spec_id}/publish` | Publish Design Spec | object |
| `POST` | `/api/v1/design-specs/{spec_id}/retire` | Retire Design Spec | object |
| `GET` | `/api/v1/design-specs/{spec_id}/preview` | Preview Design Spec | object |

### 系列地图计划

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/map-series` | List Map Series | object |
| `POST` | `/api/v1/map-series` | Create Map Series | object |
| `GET` | `/api/v1/map-series/{series_id}` | Get Map Series | object |
| `POST` | `/api/v1/map-series/{series_id}/versions` | Create Map Series Version | object |
| `POST` | `/api/v1/map-series/{series_id}/members` | Series Member Op | object |
| `GET` | `/api/v1/map-series/{series_id}/consistency` | Series Consistency | object |
| `POST` | `/api/v1/map-series/{series_id}/propagation/preview` | Series Propagation Preview | object |
| `POST` | `/api/v1/map-series/{series_id}/propagation/apply` | Series Propagation Apply | object |
| `POST` | `/api/v1/map-series/{series_id}/freeze-plan` | Series Freeze Plan | object |

### 系列出版生产

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/series-production/submit` | Submit Series Production | object |
| `GET` | `/api/v1/series-production/jobs/{job_id}` | Get Series Production Job | object |

### 报告生成

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/reports` | Create Report | ApiResponse |
| `GET` | `/api/v1/reports` | List Reports | ApiResponse |
| `GET` | `/api/v1/reports/shared/{share_code}` | Get Shared Report Info | ApiResponse |
| `GET` | `/api/v1/reports/shared/{share_code}/view` | View Shared Report | object |
| `GET` | `/api/v1/reports/{report_id}` | Get Report | ApiResponse |
| `GET` | `/api/v1/reports/{report_id}/download` | Download Report | object |
| `DELETE` | `/api/v1/reports/{report_id}/share` | Revoke Share Link | ApiResponse |
| `POST` | `/api/v1/reports/{report_id}/share` | Create Share Link | ApiResponse |

### AI对话

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/chat/completions` | Chat Completions | ChatResponse |
| `POST` | `/api/v1/chat/stream` | Chat Stream | object |
| `GET` | `/api/v1/chat/sessions` | List Sessions | SessionListResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}` | Get Session Detail | SessionDetailResponse |
| `DELETE` | `/api/v1/chat/sessions/{session_id}` | Clear Session | ClearSessionResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/clarifications/pending` | Get Pending Clarification | ClarificationEnvelope |
| `POST` | `/api/v1/chat/sessions/{session_id}/clarifications/answer` | Answer Session Clarification | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/map-state` | Push Session Map State | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-state` | Get Session Map State | SessionMapStateResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/canvas-actions` | Push Session Canvas Actions | CanvasActionsAckResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartographic-observation` | Push Cartographic Runtime Observation | CartographicObservationResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/map-action-ack` | Push Map Action Acks | MapActionAckResponse |
| `GET` | `/api/v1/chat/skills` | List Skills Api | app__schemas__chat_schema__SkillsListResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/rotate-owner-token` | Rotate Session Owner Token | RotateOwnerTokenResponse |
| `GET` | `/api/v1/chat/tools` | List Tools | ToolsListResponse |
| `POST` | `/api/v1/chat/tools/execute` | Execute Tool Direct | ToolExecuteResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/generated-files` | Get Session Generated Files | SessionGeneratedFilesResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/chart-artifacts/{ref_id}` | Get Session Chart Artifact | ChartArtifactResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/table-artifacts/{ref_id}` | Get Session Table Artifact | TableArtifactResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/plan` | Get Session Plan | SessionPlanViewResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/plans/{plan_id}/confirm` | Confirm Destructive Plan | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/model` | Get Session Model | SessionModelViewResponse |
| `PUT` | `/api/v1/chat/sessions/{session_id}/model` | Put Session Model | SessionModelPutResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/usage` | Get Session Usage | SessionUsageResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/export` | Export Session Endpoint | PortableSessionExportResponse |
| `POST` | `/api/v1/chat/sessions/import` | Import Session Endpoint | PortableSessionImportResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/fork` | Fork Session Endpoint | SessionForkResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/fork-compare` | Fork Compare Endpoint | SessionForkCompareResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/fork-merge` | Fork Merge Endpoint | SessionForkMergeResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/runtime` | Get Session Runtime | SessionRuntimeResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/pi-observability` | Get Session Pi Observability | PiObservabilityResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/context-sources` | Get Context Sources | ContextSourcesResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/context-policy` | Get Context Policy | ContextPolicyResponse |
| `PUT` | `/api/v1/chat/sessions/{session_id}/context-policy` | Put Context Policy | ContextPolicyResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/context-preview` | Post Context Preview | ContextPreviewResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/context-receipts` | Get Context Receipts | ContextReceiptsResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/context-receipts/{turn_id}` | Get Context Receipt | ContextReceiptResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/mapspec/mutations` | Apply User Mapspec Mutation | MutationApplyResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/workbench/state` | Get Workbench State | WorkbenchStateResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/workbench/artifact-status` | Get Workbench Artifact Status | WorkbenchArtifactStatusResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/scale-portrayal` | Get Scale Portrayal | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scale-portrayal` | Apply Scale Portrayal Route | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/paper-scale` | Get Paper Scale Generalization | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/paper-scale` | Apply Paper Scale Generalization Route | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/fork-tree` | Fork Tree Endpoint | SessionForkTreeResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/flow-product/inspect` | Inspect Flow | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/flow-product/preview` | Preview Flow | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/flow-product/query` | Query Flow | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/trajectory/inspect` | Inspect Trajectory | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/trajectory/build` | Build Trajectory | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/trajectory/apply` | Apply Trajectory | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/trajectory/query` | Query Trajectory | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/interaction-events` | Push Interaction Events | InteractionIngestResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/interaction-events/projection` | Get Interaction Projection | InteractionProjectionResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/situation` | Get Situation View | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/turn-chain` | Get Turn Chain | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/view-history` | Get View History | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/view-history/anchors` | Post View Anchor | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/view-history/anchors/{anchor_id}` | Delete View Anchor | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/view-history/restore/preview` | Post Restore Preview | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/view-history/restore` | Post View Restore | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/preview` | Preview Adhoc Query | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/inspect` | Inspect Source For Query | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/query-views-templates` | List Query View Templates | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views-templates/{template_id}/build` | Build Query View Template | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views` | Save Query View | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/query-views` | List Query Views | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}` | Get Query View | object |
| `PUT` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}` | Update Query View | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}` | Delete Query View | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}/status` | Set Query View Status | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}/preview-diff` | Preview Query View Diff | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}/materialize` | Materialize Query View | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/query-views/{view_id}/apply-layer` | Apply Query View Layer | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/scenario/overview` | Get Scenario Overview | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/scenario/compare` | Get Scenario Compare | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scenario/candidates` | Post Scenario Candidate | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scenario/candidates/{candidate_id}/execute` | Post Scenario Execute | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scenario/candidates/{candidate_id}/adopt` | Post Scenario Adopt | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scenario/adoptions/{adoption_id}/revert` | Post Scenario Revert | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/scenario/candidates/{candidate_id}` | Delete Scenario Candidate | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/scenario/locks` | Get Scenario Locks | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/scenario/locks` | Post Scenario Lock | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/scenario/locks/{lock_id}` | Delete Scenario Lock | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-comparison/candidates/{candidate_id}/preview` | Get Candidate Preview | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-comparison/candidates/{candidate_id}/refs/{ref_id}` | Get Candidate Ref | object |
| `PUT` | `/api/v1/chat/sessions/{session_id}/map-comparison/scene` | Sync Scene | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/map-comparison/scene` | Delete Scene | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/map-comparison/scenes` | Post Named Scene | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-comparison/scenes` | Get Named Scenes | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/map-comparison/scenes/{scene_ref_id}/restore` | Restore Scene | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-comparison/checkpoints/{revision}/spec` | Get Checkpoint Spec | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-comparison/anchors/{anchor_id}` | Get Anchor Binding | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/preview` | Preview Feature Edit | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-edits/plans/{plan_id}` | Get Feature Edit Plan | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/plans/{plan_id}/decision` | Decide Feature Edit Plan | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/undo` | Undo Feature Edit | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/redo` | Redo Feature Edit | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/history` | Feature Edit History | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-edits/policy` | Get Feature Edit Policy | object |
| `PUT` | `/api/v1/chat/sessions/{session_id}/feature-edits/policy` | Put Feature Edit Policy | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/datasets` | Create Edit Dataset | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/datasets/promote-sketch` | Promote Sketch Dataset | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/datasets/{ref_id}/editable-copy` | Make Editable Copy | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-edits/datasets/{ref_id}/qualification` | Get Edit Qualification | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/lineage` | Get Feature Lineage | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/constraints/inspect` | Inspect Feature Edit Constraints | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/impact` | Preview Feature Edit Impact | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-edits/{ref_id}/revalidate` | Revalidate Feature Edit Constraints | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals` | Create Feature Proposal | FeatureProposalSummaryResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals` | List Feature Proposals | FeatureProposalListResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}` | Get Feature Proposal | FeatureProposalDetailResponse |
| `PATCH` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}` | Update Feature Proposal | FeatureProposalSummaryResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/diff` | Get Feature Proposal Diff | FeatureProposalDiffResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/conflicts` | Get Feature Proposal Conflicts | FeatureProposalConflictsResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/resolutions` | Submit Feature Proposal Resolutions | FeatureProposalEnvelopeResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/rebase` | Rebase Feature Proposal | FeatureProposalEnvelopeResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/decisions` | Decide Feature Proposal | FeatureProposalEnvelopeResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/merge` | Merge Feature Proposal | FeatureProposalMergeResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/recovery` | Feature Proposal Recovery View | FeatureProposalRecoveryViewResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/recovery/resolve` | Resolve Feature Proposal Recovery | FeatureProposalEnvelopeResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/comments` | Comment Feature Proposal | FeatureProposalCommentsResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/audit` | Export Feature Proposal Audit | FeatureProposalAuditResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/feature-proposals/{proposal_id}/withdraw` | Withdraw Feature Proposal | FeatureProposalEnvelopeResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts` | List Contracts | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/field-contracts` | Create Contract | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts/datasets/{ref_id}/observe` | Observe Fields | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts/datasets/{ref_id}/binding` | Get Binding Status | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts/{contract_id}` | Get Contract | object |
| `PUT` | `/api/v1/chat/sessions/{session_id}/field-contracts/{contract_id}` | Revise Contract | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/field-contracts/{contract_id}/assess` | Start Assessment | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/field-contracts/{contract_id}/activate` | Activate Contract | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/field-contracts/{contract_id}/retire` | Retire Contract | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts-assessments/{assessment_id}` | Get Assessment | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/field-contracts-assessments/{assessment_id}/findings` | Assessment Findings | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-operations` | List Map Operations | MapOperationListResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/map-operations/{operation_id}` | Get Map Operation | MapOperationReceiptResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/map-operations/{operation_id}/commit` | Commit Pending Map Operation | MapOperationReceiptResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/display-confirmation` | Get Display Confirmation | DisplayConfirmationStatusResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/display-confirmation/ack` | Post Display Ack | DisplayAckResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/visual-repairs/plan` | Plan Visual Repair | VisualRepairPlanResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/visual-repairs/apply` | Apply Visual Repair | VisualRepairApplyResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/visual-repairs/reject` | Reject Visual Repair | VisualRepairRejectResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/visual-snapshots` | Upload Visual Snapshot | VisualScreenshotUploadResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/cartography-acceptance` | Get Cartography Acceptance | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-acceptance/preview-check` | Post Preview Check | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact` | Post Verify Artifact | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-acceptance/diff` | Post Acceptance Diff | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-remediation/plan` | Post Remediation Plan | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-remediation/preview` | Post Remediation Preview | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-remediation/apply` | Post Remediation Apply | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/cartography-remediation/reject` | Post Remediation Reject | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/visual-context/evidence` | Intake Visual Evidence | VisualEvidenceResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/visual-context/evidence` | List Visual Evidence | VisualEvidenceListResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/visual-context/evidence/{evidence_id}/image` | Read Visual Evidence Image | object |
| `DELETE` | `/api/v1/chat/sessions/{session_id}/visual-context/evidence/{evidence_id}` | Revoke Visual Evidence | VisualEvidenceResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/workflow-resume-anchor` | Create Workflow Resume Anchor | ResumeAnchorResponse |
| `POST` | `/api/v1/chat/workflow-resume/{anchor_id}` | Resume Workflow From Anchor | WorkflowResumeResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/runtime-interactions` | Get Runtime Interactions | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/runtime-interactions/{interaction_id}/answer` | Answer Runtime Interaction | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/runtime-interactions/{interaction_id}/cancel` | Cancel Runtime Interaction | object |
| `POST` | `/api/v1/chat/sessions/{session_id}/turns/{turn_id}/messages` | Send Turn Message | object |
| `GET` | `/api/v1/chat/sessions/{session_id}/turns/{turn_id}/queue` | Get Turn Queue | object |

### 审查会签

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals` | Create Review Proposal | ProposalProjectionResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/review/proposals` | List Review Proposals | app__schemas__review_schema__ProposalListResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}` | Get Review Proposal | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/submit` | Submit Review Proposal | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/comments` | Add Review Comment | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/decisions` | Record Review Decision | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/merge` | Merge Review Proposal | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/rebase` | Rebase Review Proposal | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/withdraw` | Withdraw Review Proposal | ProposalProjectionResponse |
| `POST` | `/api/v1/chat/sessions/{session_id}/review/proposals/{proposal_id}/supersede` | Supersede Review Proposal | ProposalProjectionResponse |
| `GET` | `/api/v1/chat/sessions/{session_id}/review/export` | Export Review Records | ReviewExportResponse |

### 评估证据

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/sessions/{session_id}/eval-evidence` | Get Eval Evidence | EvalEvidenceResponse |
| `GET` | `/api/v1/sessions/{session_id}/eval-evidence/visual/{product_ref}` | Get Visual Rule Evidence | VisualRuleEvidenceResponse |

### Agent Workbench

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/sessions/{session_id}/analysis-graph` | Get Analysis Graph | object |

### 地图管理

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/export` | Upload Map Export | MapExportResponse |
| `GET` | `/api/v1/export/diagnostics/{filename}` | Get Export Diagnostics | ExportDiagnosticsResponse |
| `POST` | `/api/v1/export/vector-pdf` | Export Map As Vector Pdf | VectorPdfExportResponse |
| `POST` | `/api/v1/export/mixed` | Export Map As Mixed | MixedMapExportResponse |
| `POST` | `/api/v1/export/pdf` | Export Map As Pdf | PdfExportResponse |
| `GET` | `/api/v1/export/download/{filename}` | Download Map Export | object |
| `POST` | `/api/v1/export/geojson` | Export Geojson | GeoJSONExportResponse |

### 任务管理

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/tasks/jobs` | List Jobs | JobListResponse |
| `GET` | `/api/v1/tasks/jobs/{job_id}` | Get Job | JobView |
| `DELETE` | `/api/v1/tasks/jobs/{job_id}` | Cancel Job | JobCancelResponse |
| `POST` | `/api/v1/tasks/jobs/{job_id}/retry` | Retry Job | JobRetryResponse |
| `GET` | `/api/v1/tasks/{task_id}` | Get Task | TaskStatusResponse |
| `DELETE` | `/api/v1/tasks/{task_id}` | Cancel Task | TaskCancelResponse |
| `GET` | `/api/v1/tasks` | List Tasks | TaskListResponse |
| `GET` | `/api/v1/tasks/status/{task_id}` | Get Celery Task Status | CeleryTaskStatusResponse |
| `DELETE` | `/api/v1/tasks/status/{task_id}` | Revoke Celery Task | CeleryTaskRevokeResponse |

### 技能作业

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/skill-jobs/catalog` | Get Catalog | SkillJobsCatalogResponse |
| `GET` | `/api/v1/skill-jobs/skills/{skill_id}` | Get Skill Detail | SkillJobSkillDetailResponse |
| `POST` | `/api/v1/skill-jobs/prepare` | Prepare | SkillJobPrepareResponse |
| `POST` | `/api/v1/skill-jobs/start` | Start | SkillJobRunView |
| `GET` | `/api/v1/skill-jobs/runs` | List Runs | SkillJobRunsListResponse |
| `GET` | `/api/v1/skill-jobs/runs/{job_id}` | Get Run | SkillJobRunView |
| `POST` | `/api/v1/skill-jobs/runs/{job_id}/cancel` | Cancel Run | SkillJobCancelResponse |
| `GET` | `/api/v1/skill-jobs/presets` | List Presets Ep | SkillJobPresetsListResponse |
| `POST` | `/api/v1/skill-jobs/presets` | Create Preset Ep | SkillJobPresetView |
| `GET` | `/api/v1/skill-jobs/presets/{preset_id}` | Get Preset Ep | SkillJobPresetView |
| `PUT` | `/api/v1/skill-jobs/presets/{preset_id}` | Update Preset Ep | SkillJobPresetView |
| `DELETE` | `/api/v1/skill-jobs/presets/{preset_id}` | Delete Preset Ep | SkillJobPresetDeleteResponse |
| `POST` | `/api/v1/skill-jobs/presets/{preset_id}/prepare` | Preset Prepare Ep | SkillJobPresetPrepareResponse |

### 地图制图

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/atlas/jobs` | Submit Atlas Export Job | AtlasSubmitResponse |
| `POST` | `/api/v1/atlas/jobs/preview-grid` | Preview Atlas Grid | AtlasGridPreviewResponse |
| `POST` | `/api/v1/atlas/jobs/preview-corridor` | Preview Atlas Corridor | AtlasGridPreviewResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/index-map` | Export Atlas Index Map | AtlasIndexMapResponse |
| `POST` | `/api/v1/atlas/jobs/preflight` | Preflight Atlas Export Job | AtlasPreflightResponse |
| `GET` | `/api/v1/atlas/jobs/{job_id}` | Get Atlas Export Job | AtlasJobDetailResponse |
| `POST` | `/api/v1/atlas/templates` | Create Atlas Template | AtlasTemplateMutationResponse |
| `GET` | `/api/v1/atlas/templates` | List Atlas Templates | AtlasTemplateListResponse |
| `GET` | `/api/v1/atlas/templates/marketplace` | List Atlas Marketplace | AtlasTemplateMarketListResponse |
| `GET` | `/api/v1/atlas/templates/{template_id}/versions` | List Atlas Template Versions | AtlasTemplateVersionsResponse |
| `POST` | `/api/v1/atlas/templates/{template_id}/versions` | Create Atlas Template Version | AtlasTemplateMutationResponse |
| `GET` | `/api/v1/atlas/templates/{template_id}` | Get Atlas Template | AtlasTemplateMutationResponse |
| `DELETE` | `/api/v1/atlas/templates/{template_id}` | Delete Atlas Template | AtlasTemplateMutationResponse |
| `GET` | `/api/v1/atlas/jobs/{job_id}/plan-diff` | Diff Atlas Job Plans | AtlasPlanDiffResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/qa-report` | Export Atlas Qa Report | AtlasQaReportExportResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/approvals/submit` | Submit Atlas Approval | AtlasApprovalResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/approvals/approve` | Approve Atlas Job | AtlasApprovalResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/approvals/reject` | Reject Atlas Job | AtlasApprovalResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/approvals/publish` | Publish Atlas Job | AtlasApprovalResponse |
| `GET` | `/api/v1/atlas/jobs/{job_id}/approvals` | Get Atlas Approval | AtlasApprovalResponse |
| `GET` | `/api/v1/atlas/jobs/{job_id}/approvals/countersign` | Get Atlas Countersign Progress | AtlasCountersignProgressResponse |
| `POST` | `/api/v1/atlas/jobs/{job_id}/approvals/delegations` | Create Atlas Delegation | AtlasDelegationResponse |
| `DELETE` | `/api/v1/atlas/jobs/{job_id}/approvals/delegations/{delegation_id}` | Withdraw Atlas Delegation | AtlasDelegationResponse |
| `GET` | `/api/v1/atlas/jobs/{job_id}/qa-report-diff` | Diff Atlas Qa Reports | AtlasQaReportDiffResponse |
| `GET` | `/api/v1/atlas/templates/subscriptions` | List Atlas Template Subscriptions | AtlasSubscriptionListResponse |
| `PUT` | `/api/v1/atlas/templates/subscriptions/{subscription_id}` | Update Atlas Template Subscription | AtlasSubscriptionView |
| `POST` | `/api/v1/atlas/templates/subscriptions/{subscription_id}/upgrade` | Upgrade Atlas Template Subscription | AtlasSubscriptionUpgradeResponse |
| `POST` | `/api/v1/atlas/templates/{template_id}/publish` | Publish Atlas Template | AtlasTemplateMutationResponse |
| `POST` | `/api/v1/atlas/templates/{template_id}/deprecate` | Deprecate Atlas Template | AtlasTemplateListResponse |
| `POST` | `/api/v1/atlas/templates/{template_id}/subscribe` | Subscribe Atlas Template | AtlasTemplateMutationResponse |
| `POST` | `/api/v1/atlas/templates/{template_id}/apply` | Apply Atlas Template | AtlasTemplateApplyResponse |

### 批量生产

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/batch-runs/plan` | Plan Batch Run | BatchPlanResponse |
| `POST` | `/api/v1/batch-runs/submit` | Submit Batch Run Route | BatchSubmitResponse |
| `GET` | `/api/v1/batch-runs/{job_id}` | Get Batch Run | BatchRunDetailResponse |
| `GET` | `/api/v1/batch-runs/{job_id}/children` | List Batch Run Children | BatchChildrenPageResponse |
| `POST` | `/api/v1/batch-runs/{job_id}/children/{child_key}/retry` | Retry Batch Child | BatchChildRetryResponse |

### 年鉴工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/yearbook/indicators` | List Yearbook Indicators | YearbookIndicatorsResponse |
| `GET` | `/api/v1/yearbook/query` | Query Yearbook | YearbookQueryResponse |
| `GET` | `/api/v1/yearbook/regions` | Search Yearbook Regions | YearbookRegionsResponse |
| `POST` | `/api/v1/yearbook/batch` | Submit Yearbook Batch Route | YearbookBatchSubmitResponse |
| `GET` | `/api/v1/yearbook/batch/{job_id}` | Get Yearbook Batch | YearbookBatchStatusResponse |
| `POST` | `/api/v1/yearbook/batch/{job_id}/publish` | Publish Yearbook Batch | YearbookPublicationView |
| `GET` | `/api/v1/yearbook/publications/{publication_id}` | Get Yearbook Publication | YearbookPublicationView |
| `POST` | `/api/v1/yearbook/publications/{publication_id}/rollback` | Rollback Yearbook Publication | YearbookPublicationView |

### Python 执行工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/sessions/{session_id}/python/runs` | Create Python Run | object |
| `GET` | `/api/v1/sessions/{session_id}/python/runs` | List Python Runs | PythonRunHistoryResponse |
| `GET` | `/api/v1/sessions/{session_id}/python/runs/{run_id}` | Get Python Run | PythonRunDetailResponse |
| `GET` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/state` | Get Python Run State | PythonRunStateResponse |
| `GET` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/outputs` | Get Python Run Outputs | PythonRunOutputsResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/cancel` | Cancel Python Run | PythonRunCancelResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/notebook/import` | Import Python Notebook | PythonNotebookImportResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/notebook/export` | Export Python Notebook | PythonNotebookExportResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/workflow` | Save Python Flow Workflow | PythonFlowWorkflowResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/env-lock` | Generate Python Run Env Lock | PythonEnvLockGenerateResponse |
| `GET` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/compare/{other_run_id}` | Compare Python Runs | PythonRunCompareResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/replay` | Replay Python Run | PythonRunReplayDraftResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/workflow/preview` | Preview Python Flow Graph | PythonWorkflowPreviewResponse |
| `POST` | `/api/v1/sessions/{session_id}/python/runs/{run_id}/publish` | Publish Python Run Artifact | PythonArtifactPublishResponse |
| `GET` | `/api/v1/sessions/{session_id}/python/workspace` | Get Python Workspace | PythonWorkspaceResponse |

### 只读地图发布

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/publications/preview` | Preview Publication | ApiResponse |
| `POST` | `/api/v1/publications` | Create Publication Draft | ApiResponse |
| `POST` | `/api/v1/publications/{publication_id}/publish` | Publish Publication | ApiResponse |
| `POST` | `/api/v1/publications/{publication_id}/link` | Create Share Link | ApiResponse |
| `DELETE` | `/api/v1/publications/{publication_id}/link` | Delete Share Link | ApiResponse |
| `POST` | `/api/v1/publications/{publication_id}/revoke` | Revoke Publication Route | ApiResponse |
| `GET` | `/api/v1/publications/{publication_id}` | Get Publication Route | ApiResponse |
| `GET` | `/api/v1/publications/sessions/{session_id}` | List Session Publications | ApiResponse |
| `GET` | `/api/v1/publications/shared/{share_code}` | Get Shared Publication | ApiResponse |
| `GET` | `/api/v1/publications/shared/{share_code}/map` | Get Shared Publication Map | ApiResponse |
| `GET` | `/api/v1/publications/shared/{share_code}/layers/{layer_id}/data` | Get Shared Layer Data | GeoJSONFeatureCollectionResponse |
| `GET` | `/api/v1/publications/shared/{share_code}/layers/{layer_id}/features` | Get Shared Layer Features | ApiResponse |
| `GET` | `/api/v1/publications/shared/{share_code}/summary` | Get Shared Summary | ApiResponse |

### 数据上传

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/upload` | Upload Files | UploadResponse |
| `GET` | `/api/v1/uploads` | List Uploads | UploadListResponse |
| `GET` | `/api/v1/uploads/{upload_id}` | Get Upload | UploadResponse |
| `DELETE` | `/api/v1/uploads/{upload_id}` | Delete Upload | UploadDeleteResponse |
| `GET` | `/api/v1/uploads/{upload_id}/geojson` | Get Upload Geojson | object |

### 数据准备

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/data-preparation/inspect` | Inspect | InspectResponse |
| `POST` | `/api/v1/data-preparation/plan` | Create Plan | PlanResponse |
| `POST` | `/api/v1/data-preparation/plan/{plan_id}/preview` | Preview Plan | PreviewResponse |
| `POST` | `/api/v1/data-preparation/plan/{plan_id}/execute` | Execute | ExecuteResponse |
| `GET` | `/api/v1/data-preparation/plans` | Plans | PlanListResponse |
| `DELETE` | `/api/v1/data-preparation/plan/{plan_id}` | Discard | DiscardPlanResponse |
| `POST` | `/api/v1/data-preparation/bindings/fields` | Bind Fields | FieldBindingResponse |
| `GET` | `/api/v1/data-preparation/plan/{plan_id}/receipt` | Plan Receipt | ReceiptSummaryOut |

### 数据导入工作台

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/data-import/batches` | 创建导入批次（多文件 staging + 成员枚举） | BatchCreateResponse |
| `GET` | `/api/v1/data-import/batches` | List Batches | BatchListResponse |
| `GET` | `/api/v1/data-import/batches/{batch_id}` | Get Batch | BatchDetailResponse |
| `DELETE` | `/api/v1/data-import/batches/{batch_id}` | Delete Batch | DeleteResponse |
| `POST` | `/api/v1/data-import/batches/{batch_id}/plan` | Save Plan | PlanSaveResponse |
| `POST` | `/api/v1/data-import/batches/{batch_id}/preview` | Preview | DataImportPreviewResponse |
| `POST` | `/api/v1/data-import/batches/{batch_id}/commit` | Commit | CommitAcceptedResponse |
| `POST` | `/api/v1/data-import/batches/{batch_id}/cancel` | Cancel | CancelResponse |
| `GET` | `/api/v1/data-import/batches/{batch_id}/receipts` | Receipts | ReceiptsResponse |
| `GET` | `/api/v1/data-import/batches/{batch_id}/diagnostics` | Get Diagnostics | object |

### 字段计算

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/field-compute/catalog` | Catalog | object |
| `POST` | `/api/v1/field-compute/describe` | Describe | object |
| `POST` | `/api/v1/field-compute/plan` | Create Plan | FieldComputePlanResponse |
| `POST` | `/api/v1/field-compute/plan/{plan_id}/preview` | Preview Plan | object |
| `POST` | `/api/v1/field-compute/plan/{plan_id}/execute` | Execute Plan | object |
| `POST` | `/api/v1/field-compute/plan/{plan_id}/cancel` | Cancel Plan | FieldComputeCancelResponse |
| `GET` | `/api/v1/field-compute/plans` | Plans | FieldComputePlanListResponse |
| `GET` | `/api/v1/field-compute/result` | Result | object |
| `GET` | `/api/v1/field-compute/project-results` | Project Results | object |
| `DELETE` | `/api/v1/field-compute/plan/{plan_id}` | Discard Plan | FieldComputeDiscardResponse |

### 栅格采样

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/raster-sampling/describe` | Describe | RasterSamplingDescribeResponse |
| `POST` | `/api/v1/raster-sampling/plan` | Create Plan | RasterSamplingPlanResponse |
| `POST` | `/api/v1/raster-sampling/plan/{plan_id}/revise` | Revise Plan | RasterSamplingPlanResponse |
| `GET` | `/api/v1/raster-sampling/plan/{plan_id}` | Get Plan | RasterSamplingPlanResponse |
| `GET` | `/api/v1/raster-sampling/plans` | List Plans | RasterSamplingPlanListResponse |
| `POST` | `/api/v1/raster-sampling/plan/{plan_id}/preview` | Preview | RasterSamplingPreviewResponse |
| `POST` | `/api/v1/raster-sampling/plan/{plan_id}/execute` | Execute | RasterSamplingExecuteResponse |
| `GET` | `/api/v1/raster-sampling/plan/{plan_id}/status` | Status | RasterSamplingStatusResponse |
| `GET` | `/api/v1/raster-sampling/results` | Results | RasterSamplingResultsResponse |
| `POST` | `/api/v1/raster-sampling/plan/{plan_id}/cancel` | Cancel | RasterSamplingCancelResponse |

### 抽样调查

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/survey/frame` | Build Frame | SurveyFrameResponse |
| `GET` | `/api/v1/survey/frames` | List Frames | FrameListResponse |
| `POST` | `/api/v1/survey/design/preview` | Preview Design | DesignPreviewResponse |
| `POST` | `/api/v1/survey/create` | Create Survey | SurveyCreateResponse |
| `GET` | `/api/v1/survey/{survey_id}` | Survey Detail | SurveyDetailResponse |
| `GET` | `/api/v1/survey/{survey_id}/progress` | Survey Progress | ProgressResponse |
| `POST` | `/api/v1/survey/{survey_id}/records` | Record Reference | RecordResponse |
| `POST` | `/api/v1/survey/{survey_id}/records/import` | Import Records | ImportResponse |
| `POST` | `/api/v1/survey/{survey_id}/adjudicate` | Adjudicate | RecordResponse |
| `POST` | `/api/v1/survey/{survey_id}/estimate` | Estimate | EstimateResponse |
| `GET` | `/api/v1/survey/{survey_id}/estimates` | List Estimates | EstimatesListResponse |
| `GET` | `/api/v1/surveys` | List Surveys | SurveyListResponse |

### 控制点影像配准 (G48)

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/georeferencing/sources/upload` | Upload Georef Source | GeorefSourceResponse |
| `GET` | `/api/v1/georeferencing/sources` | List Georef Sources | GeorefSourceListResponse |
| `GET` | `/api/v1/georeferencing/sources/{source_id}` | Get Georef Source | GeorefSourceResponse |
| `DELETE` | `/api/v1/georeferencing/sources/{source_id}` | Delete Georef Source | GeorefDeleteResponse |
| `GET` | `/api/v1/georeferencing/sources/{source_id}/image` | Stream Georef Source Image | object |
| `POST` | `/api/v1/georeferencing/plans` | Create Georef Plan | GeorefPlanResponse |
| `GET` | `/api/v1/georeferencing/plans` | List Georef Plans | GeorefPlanListResponse |
| `GET` | `/api/v1/georeferencing/plans/{plan_id}` | Get Georef Plan | GeorefPlanResponse |
| `PUT` | `/api/v1/georeferencing/plans/{plan_id}/draft` | Update Georef Draft | GeorefPlanResponse |
| `POST` | `/api/v1/georeferencing/plans/{plan_id}/gcps/import` | Import Georef Gcps | GeorefPlanResponse |
| `GET` | `/api/v1/georeferencing/plans/{plan_id}/gcps/export` | Export Georef Gcps | object |
| `POST` | `/api/v1/georeferencing/plans/{plan_id}/preview` | Preview Georef Plan | GeorefPreviewResponse |
| `GET` | `/api/v1/georeferencing/plans/{plan_id}/preview/image` | Get Georef Preview Image | object |
| `POST` | `/api/v1/georeferencing/plans/{plan_id}/execute` | Execute Georef Plan | GeorefExecuteResponse |
| `POST` | `/api/v1/georeferencing/plans/{plan_id}/cancel` | Cancel Georef Plan | GeorefJobStatusResponse |
| `GET` | `/api/v1/georeferencing/plans/{plan_id}/status` | Get Georef Status | GeorefJobStatusResponse |
| `POST` | `/api/v1/georeferencing/plans/{plan_id}/bind-layer` | Bind Georef Mapspec Layer | GeorefBindLayerResponse |
| `GET` | `/api/v1/georeferencing/artifacts/{artifact_id}/download` | Download Georef Artifact | object |

### 知识库管理

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/knowledge/documents` | Add Document | ApiResponse |
| `GET` | `/api/v1/knowledge/documents` | List Documents | ApiResponse |
| `GET` | `/api/v1/knowledge/search` | Semantic Search | ApiResponse |
| `DELETE` | `/api/v1/knowledge/document/{document_id}` | Delete Document | ApiResponse |
| `POST` | `/api/v1/knowledge/retrieve-context` | Retrieve Context | ApiResponse |

### 系统配置

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/config/llm` | Get Llm Config | LLMConfigResponse |
| `POST` | `/api/v1/config/llm` | Update Llm Config | LLMConfigUpdateResponse |
| `POST` | `/api/v1/config/llm/test` | Test Llm Config | LLMTestResponse |
| `POST` | `/api/v1/config/rag/test` | Test Rag Config | RagTestResponse |
| `GET` | `/api/v1/config/skills` | List Skills | app__schemas__config_schema__SkillsListResponse |
| `POST` | `/api/v1/config/skills/upload` | Upload Skill | SkillUploadResponse |
| `POST` | `/api/v1/config/skills/refresh` | Refresh Skills | RefreshSkillsResponse |

### 探索引擎

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/explorer/start` | Start Exploration | StartExploreResponse |
| `GET` | `/api/v1/explorer/status/{task_id}` | Get Task Status | ExploreStatusResponse |
| `POST` | `/api/v1/explorer/abort/{task_id}` | Abort Task | ExploreAbortResponse |
| `GET` | `/api/v1/explorer/stream/{task_id}` | Stream Progress | object |

### 地图制图模板

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/templates` | 查询地图制图模板列表 | Page_TemplateView_ |
| `POST` | `/api/v1/templates` | 另存为新模板 (Save as Template) | TemplateView |
| `GET` | `/api/v1/templates/{template_id}` | 获取模板详情 (含 payload) | TemplateView |
| `DELETE` | `/api/v1/templates/{template_id}` | 删除用户模板 | TemplateDeleteResponse |

### 栅格图层

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/sessions/{session_id}/raster/{raster_id}.png` | Serve a raster layer's rendered PNG (MapSpec `type:"raster"` source). | object |

### 项目工作区

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects` | Create Project | ProjectResponse |
| `GET` | `/api/v1/projects` | List Projects | Page_ProjectSummary_ |
| `GET` | `/api/v1/projects/{project_id}` | Get Project | ProjectResponse |
| `PUT` | `/api/v1/projects/{project_id}` | Update Project | ProjectResponse |
| `POST` | `/api/v1/projects/{project_id}/datasets` | Attach Dataset | ProjectDatasetResponse |
| `GET` | `/api/v1/projects/{project_id}/datasets` | List Datasets | Page_ProjectDatasetSummary_ |
| `DELETE` | `/api/v1/projects/{project_id}/datasets/{dataset_id}` | Detach Dataset | DatasetDetachResponse |
| `GET` | `/api/v1/projects/{project_id}/artifacts` | List Artifacts | Page_ArtifactSummary_ |
| `POST` | `/api/v1/projects/{project_id}/workflows` | Save Workflow | WorkflowResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows` | List Workflows | Page_WorkflowSummary_ |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/run` | Run Workflow | WorkflowRunResponse |
| `GET` | `/api/v1/projects/{project_id}/runs` | List Runs | Page_WorkflowRunSummary_ |
| `POST` | `/api/v1/projects/{project_id}/runs/compare` | Compare Runs | RunComparisonResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/revisions` | List Workflow Revisions | Page_WorkflowRevisionSummary_ |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/revisions/{revision_id}` | Get Workflow Revision | WorkflowRevisionResponse |
| `GET` | `/api/v1/projects/{project_id}/runs/{run_id}` | Get Run Detail | WorkflowRunResponse |
| `POST` | `/api/v1/projects/{project_id}/runs/{run_id}/replay` | Replay Run | WorkflowRunResponse |
| `POST` | `/api/v1/projects/{project_id}/runs/{run_id}/rerun` | Rerun From Step | WorkflowRunResponse |
| `POST` | `/api/v1/projects/{project_id}/runs/{run_id}/promote-artifacts` | Promote Run Artifacts Endpoint | PromoteArtifactsResponse |
| `GET` | `/api/v1/projects/{project_id}/map-products` | List Map Products | Page_MapProductVersionSummary_ |
| `POST` | `/api/v1/projects/{project_id}/map-products` | Record Map Product Version | MapProductVersionResponse |
| `GET` | `/api/v1/projects/{project_id}/map-products/{version_no}` | Get Map Product Version | MapProductVersionResponse |
| `GET` | `/api/v1/projects/{project_id}/map-products/{from_version_no}/diff/{to_version_no}` | Diff Map Product Versions | MapProductDiffResponse |
| `GET` | `/api/v1/projects/{project_id}/map-products/{version_no}/open` | Open Map Product Version | MapProductOpenResponse |
| `POST` | `/api/v1/projects/{project_id}/map-products/{version_no}/restore` | Restore Map Product Version | MapProductRestoreResponse |
| `POST` | `/api/v1/projects/{project_id}/map-products/{version_no}/fork` | Fork Map Product Version | MapProductVersionResponse |
| `POST` | `/api/v1/projects/{project_id}/map-products/merge` | Merge Map Product Versions | MapProductVersionResponse |
| `POST` | `/api/v1/projects/{project_id}/map-products/{version_no}/rerun` | Rerun Map Product Version | MapProductRerunResponse |
| `POST` | `/api/v1/projects/{project_id}/quality-audit` | Audit Spatial Quality | QualityAuditResponse |
| `POST` | `/api/v1/projects/{project_id}/repair` | Repair Spatial Dataset | RepairResponse |
| `GET` | `/api/v1/projects/artifacts/{artifact_id}/lineage` | Get Artifact Lineage | ArtifactLineageResponse |
| `POST` | `/api/v1/projects/artifacts/{artifact_id}/pin` | Pin Artifact Endpoint | ArtifactPinResponse |
| `DELETE` | `/api/v1/projects/artifacts/{artifact_id}/pin` | Unpin Artifact Endpoint | ArtifactPinResponse |
| `POST` | `/api/v1/projects/artifacts/{artifact_id}/clone` | Clone Artifact Endpoint | ArtifactCloneResponse |
| `GET` | `/api/v1/projects/{project_id}/data-usage` | Get Project Data Usage | DataUsageResponse |
| `POST` | `/api/v1/projects/{project_id}/data-gc/plan` | Plan Project Data Gc | DataGcPlanResponse |
| `POST` | `/api/v1/projects/{project_id}/data-gc/execute` | Execute Project Data Gc | DataGcExecuteResponse |
| `GET` | `/api/v1/projects/{project_id}/carto-memory` | List Carto Memory | CartoMemoryListResponse |
| `DELETE` | `/api/v1/projects/{project_id}/carto-memory/{fact_id}` | Retire Carto Fact | CartoFactActionResponse |
| `POST` | `/api/v1/projects/{project_id}/carto-memory/{fact_id}/activate` | Activate Carto Fact | CartoFactActionResponse |
| `POST` | `/api/v1/projects/{project_id}/workspace/snapshots` | Save Workspace Snapshot | WorkspaceSnapshotSaveResponse |
| `GET` | `/api/v1/projects/{project_id}/workspace/snapshots` | List Workspace Snapshots | WorkspaceSnapshotListResponse |
| `GET` | `/api/v1/projects/{project_id}/workspace/snapshots/{snapshot_id}` | Inspect Workspace Snapshot | WorkspaceSnapshotInspectResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workspace/snapshots/{snapshot_id}` | Delete Workspace Snapshot | WorkspaceSnapshotDeleteResponse |
| `POST` | `/api/v1/projects/{project_id}/workspace/snapshots/{snapshot_id}/restore` | Restore Workspace Snapshot | WorkspaceSnapshotRestoreResponse |
| `POST` | `/api/v1/projects/{project_id}/workspace/snapshots/{snapshot_id}/clone` | Clone Workspace Snapshot | WorkspaceSnapshotCloneResponse |
| `GET` | `/api/v1/projects/{project_id}/workspace` | Describe Workspace | WorkspaceDescribeResponse |
| `GET` | `/api/v1/projects/{project_id}/usage-summary` | 项目级用量汇总（按会话/模型/调用方） | ProjectUsageSummaryResponse |
| `POST` | `/api/v1/projects/{project_id}/runs/{run_id}/resume` | Resume Run | WorkflowRunResponse |

### Workflow Templates

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/revisions` | Save Workflow Revision Conditional | WorkflowResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/templates` | Save Workflow Template | TemplateSaveResponse |
| `GET` | `/api/v1/projects/{project_id}/workflow-templates` | List Workflow Templates | TemplateListResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/instantiate` | Instantiate Workflow Template | TemplateInstantiateResponse |
| `GET` | `/api/v1/projects/{project_id}/workflow-template-market` | List Workflow Template Market | TemplateMarketListResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/publish` | Publish Workflow Template | TemplateSaveResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/countersign-config` | Configure Workflow Template Countersign | TemplateCountersignConfigResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/countersign` | Countersign Workflow Template | TemplateCountersignProgressResponse |
| `GET` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/countersign` | Get Workflow Template Countersign | TemplateCountersignProgressResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/countersign/delegations` | Delegate Workflow Template Countersign | TemplateDelegationResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/countersign/delegations/{delegation_id}` | Withdraw Workflow Template Delegation | TemplateDelegationResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/deprecate` | Deprecate Workflow Template | TemplateSaveResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-templates/{template_id}/subscribe` | Subscribe Workflow Template | TemplateSaveResponse |
| `GET` | `/api/v1/projects/{project_id}/template-subscriptions` | List Template Subscriptions | SubscriptionListResponse |
| `PUT` | `/api/v1/projects/{project_id}/template-subscriptions/{subscription_id}` | Update Template Subscription | SubscriptionView |
| `POST` | `/api/v1/projects/{project_id}/template-subscriptions/{subscription_id}/upgrade` | Upgrade Template Subscription | SubscriptionUpgradeResponse |
| `GET` | `/api/v1/projects/{project_id}/approval-roles` | List Approval Roles | ApprovalRoleListResponse |
| `PUT` | `/api/v1/projects/{project_id}/approval-roles` | Set Approval Roles | ApprovalRoleSetResponse |

### 数据质量 V9

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/data-quality/rules` | List Rules | object |
| `POST` | `/api/v1/data-quality/evaluate` | Evaluate Quality | object |
| `POST` | `/api/v1/data-quality/reports` | Submit Quality Report | object |
| `GET` | `/api/v1/data-quality/reports` | List Quality Reports | Page_Dict_str__Any__ |
| `GET` | `/api/v1/data-quality/reports/{report_id}` | Get Quality Report | object |
| `POST` | `/api/v1/data-quality/autofix/dry-run` | Autofix Dry Run | object |
| `POST` | `/api/v1/data-quality/autofix/apply` | Autofix Apply | object |
| `POST` | `/api/v1/data-quality/profile` | Unified Profile | object |

### 数据就绪

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/dataset-readiness/preflight` | Dataset Readiness Preflight | object |

### 公开数据源健康

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/public-source-status` | Get Public Source Status | object |

### 数据生命周期 V9

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/data-lifecycle/objects` | List Lifecycle Objects | Page_Dict_str__Any__ |
| `POST` | `/api/v1/data-lifecycle/assess` | Run Assess | object |
| `GET` | `/api/v1/data-lifecycle/policies` | List Policies | object |
| `PUT` | `/api/v1/data-lifecycle/policies/{name}` | Upsert Policy | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans` | Create Plan | object |
| `GET` | `/api/v1/data-lifecycle/gc/plans` | List Plans | Page_Dict_str__Any__ |
| `GET` | `/api/v1/data-lifecycle/gc/plans/{plan_id}` | Get Plan Detail | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/approve` | Approve Plan | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/reject` | Reject Plan | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/cancel` | Cancel Plan | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/execute` | Execute Plan Endpoint | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/rollback` | Rollback Plan Endpoint | object |
| `POST` | `/api/v1/data-lifecycle/gc/plans/{plan_id}/purge` | Purge Plan Endpoint | object |

### 地图制图模板 V9（版本化）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/templates/{template_id}/versions` | List Versions | object |
| `POST` | `/api/v1/templates/{template_id}/versions` | Create Version Endpoint | object |
| `GET` | `/api/v1/templates/{template_id}/versions/{version}` | Get Version Endpoint | object |
| `POST` | `/api/v1/templates/{template_id}/versions/{version}/deprecate` | Deprecate Version Endpoint | object |

### 组合模板资产（G04）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/composition-template-assets` | List Composition Template Assets | object |
| `POST` | `/api/v1/composition-template-assets` | Create Composition Template Asset | object |
| `GET` | `/api/v1/composition-template-assets/{asset_id}` | Get Composition Template Asset | object |
| `POST` | `/api/v1/composition-template-assets/{asset_id}/versions` | New Asset Version | object |
| `POST` | `/api/v1/composition-template-assets/{asset_id}/versions/{revision}/publish` | Publish Asset Version | object |
| `POST` | `/api/v1/composition-template-assets/{asset_id}/retire` | Retire Asset Route | object |
| `POST` | `/api/v1/composition-template-assets/{asset_id}/restore/{revision}` | Restore Asset Revision | object |

### Data Fabric / 数据织网

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/data-fabric/sources` | Create Data Source | SourceCreateResponse |
| `GET` | `/api/v1/data-fabric/sources` | List Data Sources | SourceListResponse |
| `GET` | `/api/v1/data-fabric/sources/{source_id}` | Get Data Source | SourceDetailResponse |
| `DELETE` | `/api/v1/data-fabric/sources/{source_id}` | Delete Data Source | SourceDeleteResponse |
| `POST` | `/api/v1/data-fabric/sources/{source_id}/probe` | Probe Data Source | SourceProbeResponse |
| `POST` | `/api/v1/data-fabric/sources/{source_id}/sync` | Sync Data Source Catalog | SourceSyncResponse |
| `GET` | `/api/v1/data-fabric/catalog` | List Spatial Catalog | CatalogListResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}` | Get Catalog Item | CatalogItemResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/descriptor` | Get Catalog Item Descriptor | CatalogDescriptorResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/preview` | Preview Catalog Item | CatalogPreviewResponse |
| `POST` | `/api/v1/data-fabric/catalog/{item_id}/explain` | Explain Catalog Item | CatalogExplainResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/tiles/{z}/{x}/{y}.pbf` | Get Catalog Mvt Tile | object |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/pmtiles-tiles/{z}/{x}/{y}` | Get Catalog Pmtiles Tile | object |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/ogc-tiles/{z}/{x}/{y}` | Get Catalog Ogc Tile | object |
| `POST` | `/api/v1/data-fabric/catalog/{item_id}/query` | Query Catalog Item | CatalogQueryResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/features` | Get Catalog Item Features Page | CatalogFeaturesPageResponse |
| `GET` | `/api/v1/data-fabric/catalog/{item_id}/features/stream` | Stream Catalog Item Features Http | object |
| `POST` | `/api/v1/data-fabric/materialize` | Materialize Catalog Item | MaterializeResponse |

### Data Delivery / 数据交付

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/data-delivery/capabilities` | Delivery Capabilities | DeliveryCapabilitiesResponse |
| `POST` | `/api/v1/data-delivery/preview` | Delivery Preview | DeliveryPreview |
| `POST` | `/api/v1/data-delivery/jobs` | Create Delivery Job | DeliveryJobCreateResponse |
| `GET` | `/api/v1/data-delivery/jobs` | List Jobs | array |
| `GET` | `/api/v1/data-delivery/jobs/{job_id}` | Get Job | DeliveryJobView |
| `GET` | `/api/v1/data-delivery/jobs/{job_id}/download` | Download Delivery | object |

### 图层数据

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/layers/data/{ref_id}/selection` | Create Selection Handle | SelectionHandleResponse |
| `GET` | `/api/v1/layers/data/{ref_id}/selection/{handle}` | Get Selection Handle | SelectionHandleResponse |
| `DELETE` | `/api/v1/layers/data/{ref_id}/selection/{handle}` | Release Selection Handle | SelectionReleaseResponse |
| `GET` | `/api/v1/layers/data/{ref_id}/selection/{handle}/features` | Get Selection Features Page | SelectionFeaturesPageResponse |
| `POST` | `/api/v1/layers/data/{ref_id}/selection/{handle}/materialize` | Materialize Selection Handle | SelectionMaterializeResponse |

### 跨图层拓扑工作台 G31

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/topology-workbench/rules/catalog` | Rules Catalog | object |
| `POST` | `/api/v1/topology-workbench/rulesets` | Create Ruleset Route | object |
| `GET` | `/api/v1/topology-workbench/rulesets` | List Rulesets Route | Page_Dict_str__Any__ |
| `GET` | `/api/v1/topology-workbench/rulesets/{ruleset_id}` | Get Ruleset Route | object |
| `PUT` | `/api/v1/topology-workbench/rulesets/{ruleset_id}` | Update Ruleset Route | object |
| `POST` | `/api/v1/topology-workbench/runs` | Submit Run Route | object |
| `GET` | `/api/v1/topology-workbench/runs` | List Runs Route | Page_Dict_str__Any__ |
| `GET` | `/api/v1/topology-workbench/runs/{run_id}` | Get Run Route | object |
| `GET` | `/api/v1/topology-workbench/runs/{run_id}/findings` | List Findings Route | object |
| `GET` | `/api/v1/topology-workbench/findings/{finding_id}` | Get Finding Route | object |
| `GET` | `/api/v1/topology-workbench/findings/{finding_id}/witness` | Get Finding Witness Route | object |
| `POST` | `/api/v1/topology-workbench/findings/{finding_id}/exception` | Accept Exception Route | object |
| `GET` | `/api/v1/topology-workbench/exceptions` | List Exceptions Route | object |
| `DELETE` | `/api/v1/topology-workbench/exceptions/{exception_id}` | Revoke Exception Route | object |
| `POST` | `/api/v1/topology-workbench/findings/{finding_id}/repair` | Repair Candidates Route | object |
| `POST` | `/api/v1/topology-workbench/findings/{finding_id}/repair/preview` | Repair Preview Route | object |
| `POST` | `/api/v1/topology-workbench/runs/{run_id}/recheck` | Recheck Route | object |
| `POST` | `/api/v1/topology-workbench/runs/{run_id}/export` | Export Route | object |

### Lakehouse / 空间数据湖仓

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/lakehouse/objects/{data_object_id}` | Get Lakehouse Object | object |
| `POST` | `/api/v1/lakehouse/vector/scan` | Scan Lakehouse Vector | object |
| `POST` | `/api/v1/lakehouse/cubes` | Build Lakehouse Cube | object |
| `POST` | `/api/v1/lakehouse/cubes/window` | Read Lakehouse Cube Window | object |
| `POST` | `/api/v1/lakehouse/cubes/revise` | Revise Lakehouse Cube | object |
| `POST` | `/api/v1/lakehouse/objects/{data_object_id}/verify` | Verify Lakehouse Object | object |
| `POST` | `/api/v1/lakehouse/cubes/rs` | Build Rs Lakehouse Cube | object |
| `POST` | `/api/v1/lakehouse/cubes/labeled/window` | Read Lakehouse Labeled Window | object |
| `POST` | `/api/v1/lakehouse/publish` | Publish Lakehouse Objects | object |
| `POST` | `/api/v1/lakehouse/revoke` | Revoke Lakehouse Objects | object |
| `GET` | `/api/v1/lakehouse/catalog` | Search Lakehouse Catalog | object |
| `GET` | `/api/v1/lakehouse/catalog/stac` | Lakehouse Catalog Stac | object |
| `POST` | `/api/v1/lakehouse/objects/{data_object_id}/scrub` | Scrub Lakehouse Object | object |
| `POST` | `/api/v1/lakehouse/gc/plan` | Plan Lakehouse Gc | object |
| `POST` | `/api/v1/lakehouse/gc/execute` | Execute Lakehouse Gc | object |
| `GET` | `/api/v1/lakehouse/objects/{data_object_id}/lineage` | Get Lakehouse Object Lineage | object |
| `GET` | `/api/v1/lakehouse/projects/{project_id}/objects/{object_id}` | Get Project Lakehouse Object | object |

### Lakehouse / 数据集版本（V8）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/lakehouse/datasets` | Create Lakehouse Dataset | object |
| `GET` | `/api/v1/lakehouse/datasets` | List Lakehouse Datasets | object |
| `GET` | `/api/v1/lakehouse/datasets/{dataset_id}` | Get Lakehouse Dataset | object |
| `GET` | `/api/v1/lakehouse/datasets/{dataset_id}/versions` | List Lakehouse Dataset Versions | object |
| `GET` | `/api/v1/lakehouse/datasets/{dataset_id}/versions/{version_id}` | Resolve Lakehouse Dataset Version | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/commit` | Commit Lakehouse Dataset Version | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/branches` | Create Lakehouse Dataset Branch | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/tags` | Create Lakehouse Dataset Tag | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/rollback` | Rollback Lakehouse Dataset | object |
| `GET` | `/api/v1/lakehouse/datasets/{dataset_id}/lineage` | Get Lakehouse Dataset Lineage | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/retention/plan` | Plan Lakehouse Dataset Retention | object |
| `POST` | `/api/v1/lakehouse/datasets/{dataset_id}/retention/execute` | Execute Lakehouse Dataset Retention | object |

### Cube 活窗口（GOAL-20261129-05）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/cube-window/describe` | Describe Cube Window Viewport | object |
| `POST` | `/api/v1/cube-window/open` | Open Cube Window Viewport | CubeViewportOpenReceipt |
| `POST` | `/api/v1/cube-window/compare` | Compare Cube Window | CubeCompareReceipt |
| `POST` | `/api/v1/cube-window/series` | Cube Window Series | object |
| `POST` | `/api/v1/cube-window/freeze` | Freeze Cube Window | object |

### Extension Marketplace / 扩展市场（只读）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/extensions/marketplace/packages` | Search Packages | object |
| `GET` | `/api/v1/extensions/marketplace/packages/{package_id}` | Get Package | object |
| `GET` | `/api/v1/extensions/marketplace/packages/{package_id}/versions/{version}` | Get Package Version | object |
| `GET` | `/api/v1/extensions/marketplace/packages/{package_id}/versions/{version}/download` | Download Package | object |

### GeoCompute / 执行平面

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/geocompute/plans/validate` | Validate Execution Plan | PlanValidateResponse |
| `POST` | `/api/v1/geocompute/plans/execute` | Execute Execution Plan | PlanExecuteResponse |
| `POST` | `/api/v1/geocompute/plans/runs` | Submit Execution Plan | PlanRunSubmitResponse |
| `GET` | `/api/v1/geocompute/runs` | List Execution Runs | RunsListResponse |
| `GET` | `/api/v1/geocompute/cluster/metrics` | Cluster Metrics | ClusterMetricsResponse |
| `GET` | `/api/v1/geocompute/runs/{run_id}` | Get Execution Run | RunDetailResponse |
| `POST` | `/api/v1/geocompute/plans/runs/{run_id}/cancel` | Cancel Execution Run | PlanRunCancelResponse |
| `POST` | `/api/v1/geocompute/runs/{run_id}/cancel` | Cancel Execution Run | RunCancelResponse |
| `GET` | `/api/v1/geocompute/runs/{run_id}/summary` | Get Execution Run Summary | RunSummaryResponse |
| `GET` | `/api/v1/geocompute/runs/{run_id}/events` | List Run Events | RunEventsResponse |
| `GET` | `/api/v1/geocompute/cluster/workers` | Cluster Workers | ClusterWorkersResponse |
| `GET` | `/api/v1/geocompute/cluster/runs/stuck` | Cluster Stuck Runs | ClusterStuckRunsResponse |
| `POST` | `/api/v1/geocompute/cluster/runs/{run_id}/reset` | Cluster Reset Run | ClusterRunResetResponse |
| `POST` | `/api/v1/geocompute/cluster/ledger/limits` | Cluster Set Ledger Limits | LedgerLimitsResponse |
| `POST` | `/api/v1/geocompute/plans/drift-check` | Drift Check | PlanDriftCheckResponse |

### Workflow Runtime V5

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/workflow-runtime/packages/register` | Register Package | PackageRegisterResponse |
| `POST` | `/api/v1/workflow-runtime/packages/{package_id}/publish` | Publish Package | PackagePublishResponse |
| `GET` | `/api/v1/workflow-runtime/packages` | List Packages | PackageListResponse |
| `GET` | `/api/v1/workflow-runtime/packages/{package_id}/versions` | Package Versions | PackageVersionsResponse |
| `POST` | `/api/v1/workflow-runtime/instances` | Create Instance | InstanceCreateResponse |
| `GET` | `/api/v1/workflow-runtime/instances` | List Instances | InstanceListResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/run` | Run Instance | InstanceRunResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/cancel` | Cancel Instance | InstanceCancelResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/changes` | Apply Changes | InstanceChangesResponse |
| `GET` | `/api/v1/workflow-runtime/instances/{instance_id}` | Get Instance | InstanceDetailResponse |
| `GET` | `/api/v1/workflow-runtime/instances/{instance_id}/recompute-plan` | Dry Run Plan | RecomputePlanResponse |
| `GET` | `/api/v1/workflow-runtime/instances/{instance_id}/events` | Get Events | InstanceEventsResponse |
| `GET` | `/api/v1/workflow-runtime/instances/{instance_id}/nodes/{node_id}` | Get Node Detail | NodeDetailResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/nodes/{node_id}/retry` | Retry Node | NodeRetryResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/nodes/cancel` | Cancel Nodes | NodesCancelResponse |
| `POST` | `/api/v1/workflow-runtime/instances/{instance_id}/clone` | Clone Instance | InstanceCloneResponse |
| `GET` | `/api/v1/workflow-runtime/instances/{instance_id}/debug` | Debug Instance | InstanceDebugResponse |

### Workflow Compiler（会话轨迹 → 工作流草稿）

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/workflows/from-session` | Compile Workflow From Session | WorkflowCompileResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}` | Get Workflow Detail | WorkflowResponse |
| `PUT` | `/api/v1/projects/{project_id}/workflows/{workflow_id}` | Update Workflow Draft | WorkflowResponse |

### Workflow Run Compare

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/runs/compare` | Compare Workflow Runs | RunCompareResponse |

### Workflow Schedules

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules` | Create Schedule | ScheduleMutationResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules` | List Schedules | ScheduleListResponse |
| `PUT` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}` | Update Schedule | ScheduleMutationResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}` | Delete Schedule | ScheduleActionResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/pause` | Pause Schedule | ScheduleMutationResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/resume` | Resume Schedule | ScheduleMutationResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/run-now` | Run Schedule Now | ScheduleMutationResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/runs` | List Schedule Runs | ScheduleRunListResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/preview` | Preview Schedule | SchedulePreviewResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/metrics` | Get Workflow Run Metrics | WorkflowRunMetricsResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/budgets` | Create Workflow Budget | BudgetMutationResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/budgets` | List Workflow Budgets | BudgetListResponse |
| `PUT` | `/api/v1/projects/{project_id}/workflows/budgets/{budget_id}` | Update Workflow Budget | BudgetMutationResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workflows/budgets/{budget_id}` | Delete Workflow Budget | BudgetListResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/budget-events` | List Workflow Budget Events | BudgetEventListResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/costs` | Get Workflow Costs | WorkflowCostsResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/workflow-slas` | Create Workflow Sla | SlaMutationResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/workflow-slas` | List Workflow Slas | SlaListResponse |
| `PUT` | `/api/v1/projects/{project_id}/workflows/workflow-slas/{sla_id}` | Update Workflow Sla | SlaMutationResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workflows/workflow-slas/{sla_id}` | Delete Workflow Sla | SlaListResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/workflow-sla-compliance` | Get Workflow Sla Compliance | SlaComplianceResponse |

### Workflow Notifications

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/projects/{project_id}/workflow-notifications` | List Workflow Notifications | NotificationListResponse |
| `POST` | `/api/v1/projects/{project_id}/workflow-notifications/{notification_id}/read` | Mark Workflow Notification Read | NotificationReadResponse |

### Notification Subscriptions

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/notification-subscriptions` | Create Notification Subscription | NotificationSubscriptionCreateResponse |
| `GET` | `/api/v1/projects/{project_id}/notification-subscriptions` | List Notification Subscriptions | NotificationSubscriptionListResponse |
| `GET` | `/api/v1/projects/{project_id}/notification-subscriptions/{subscription_id}` | Get Notification Subscription | NotificationSubscriptionMutationResponse |
| `PUT` | `/api/v1/projects/{project_id}/notification-subscriptions/{subscription_id}` | Update Notification Subscription | NotificationSubscriptionMutationResponse |
| `DELETE` | `/api/v1/projects/{project_id}/notification-subscriptions/{subscription_id}` | Delete Notification Subscription | NotificationSubscriptionDeleteResponse |
| `GET` | `/api/v1/projects/{project_id}/notification-subscriptions/{subscription_id}/deliveries` | List Subscription Deliveries | NotificationDeliveryListResponse |
| `POST` | `/api/v1/projects/{project_id}/notification-deliveries/{delivery_id}/redeliver` | Redeliver Notification Delivery | NotificationRedeliverResponse |
| `GET` | `/api/v1/projects/{project_id}/notification-deliveries/health` | Notification Delivery Health | DeliveryHealthListResponse |

### Workflow Webhooks

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/hooks` | Create Workflow Hook | HookCreateResponse |
| `GET` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/hooks` | List Workflow Hooks | HookListResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/hooks/{hook_id}/rotate` | Rotate Workflow Hook | HookRotateResponse |
| `DELETE` | `/api/v1/projects/{project_id}/workflows/{workflow_id}/hooks/{hook_id}` | Delete Workflow Hook | HookActionResponse |
| `POST` | `/api/v1/hooks/workflows/{token}` | Trigger Workflow Webhook | WebhookTriggerResponse |

### Workflow Portable

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/projects/{project_id}/workflows/export` | Export Workflows Bundle | WorkflowExportResponse |
| `POST` | `/api/v1/projects/{project_id}/workflows/import` | Import Workflows Bundle | WorkflowImportResponse |

### Workflow Run Recovery

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/runs/{run_id}/rerun-diff` | Rerun Diff | RunRerunDiffResponse |

### Model Authoring / 模型构建器

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/model-authoring/capabilities` | List Capabilities | CapabilitiesResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models` | Create Model | ModelDraftResponse |
| `GET` | `/api/v1/model-authoring/projects/{project_id}/models` | List Models | ModelListResponse |
| `GET` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}` | Get Model | ModelDraftResponse |
| `PUT` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}` | Update Model | ModelDraftResponse |
| `DELETE` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}` | Delete Model | ModelDeleteResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/diff` | Diff Model | ModelDiffResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/trace-promotions/preview` | Preview Trace Promotion | TracePromotionResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/trace-promotions/drafts` | Create Draft From Trace | TracePromotionResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/validate-execution` | Validate Draft Execution | ModelDraftValidationResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/validate` | Validate Model | ModelValidateResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/publish` | Publish Model | ModelPublishResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/instantiate` | Instantiate Model | ModelInstantiateResponse |
| `POST` | `/api/v1/model-authoring/instances/{instance_id}/run` | Run Instance | ModelRunResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/reusable-models` | Find Reusable Models | ReusableModelResponse |
| `GET` | `/api/v1/model-authoring/projects/{project_id}/catalog` | Model Catalog | ModelCatalogResponse |
| `GET` | `/api/v1/model-authoring/projects/{project_id}/models/{model_slug}/export` | Export Model | ModelExportResponse |
| `POST` | `/api/v1/model-authoring/projects/{project_id}/models/import` | Import Model | ModelDraftResponse |

### Mission Runtime

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/mission-runtime/health` | Mission Health | object |
| `POST` | `/api/v1/mission-runtime/missions` | Create Mission | object |
| `GET` | `/api/v1/mission-runtime/missions/{mission_id}` | Get Mission | object |
| `GET` | `/api/v1/mission-runtime/missions/{mission_id}/diagnostics` | Mission Diagnostics | object |
| `POST` | `/api/v1/mission-runtime/missions/{mission_id}/start` | Start Mission | object |
| `POST` | `/api/v1/mission-runtime/missions/{mission_id}/suspend` | Suspend Mission | object |
| `POST` | `/api/v1/mission-runtime/missions/{mission_id}/resume` | Resume Mission | object |
| `POST` | `/api/v1/mission-runtime/missions/{mission_id}/cancel` | Cancel Mission | object |

### Project Runtime

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/runtime-snapshots` | Save Runtime Snapshot | RuntimeSnapshotSaveResponse |
| `GET` | `/api/v1/projects/{project_id}/runtime-snapshots` | List Runtime Snapshots | RuntimeSnapshotListResponse |
| `GET` | `/api/v1/projects/{project_id}/runtime-snapshots/{snapshot_id}` | Inspect Runtime Snapshot | RuntimeSnapshotInspectResponse |
| `DELETE` | `/api/v1/projects/{project_id}/runtime-snapshots/{snapshot_id}` | Delete Runtime Snapshot | RuntimeSnapshotDeleteResponse |
| `POST` | `/api/v1/projects/{project_id}/runtime-snapshots/{snapshot_id}/resume` | Resume Runtime Snapshot | RuntimeSnapshotResumeResponse |

### Project Data Refresh (G10)

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/data-refresh/check` | Check Updates | CheckReceipt |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/sources` | List Sources | object |
| `POST` | `/api/v1/projects/{project_id}/data-refresh/preview` | Preview Refresh | RefreshProposal |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/proposals` | List Proposals | app__schemas__project_data_refresh_schema__ProposalListResponse |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}` | Get Proposal | RefreshProposal |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/status` | Proposal Status | StatusResponse |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/explain` | Explain Stale | object |
| `POST` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/execute` | Execute Candidate | ExecuteRefreshResponse |
| `GET` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/compare` | Compare Candidate | object |
| `POST` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/adopt` | Adopt Candidate | AdoptionReceipt |
| `POST` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/discard` | Discard Candidate | AdoptionReceipt |
| `POST` | `/api/v1/projects/{project_id}/data-refresh/proposals/{proposal_id}/rollback` | Rollback Candidate | AdoptionReceipt |

### Project Knowledge

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/projects/{project_id}/knowledge/card` | Get Knowledge Card | CardResponse |
| `GET` | `/api/v1/projects/{project_id}/knowledge/search` | Search Knowledge | object |
| `GET` | `/api/v1/projects/{project_id}/knowledge/reuse-candidates` | Get Reuse Candidates | object |
| `POST` | `/api/v1/projects/{project_id}/knowledge/rebuild` | Rebuild Knowledge | RebuildResponse |

### GeoAI

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/geoai/models` | GeoAI 模型清单（按任务过滤） | object |
| `GET` | `/api/v1/geoai/status` | GeoAI 平台状态（encoder/embedding cache） | object |
| `POST` | `/api/v1/geoai/prompt-segment` | 可提示分割（GeoPrompt artifact 或 points/boxes；含多候选） | object |
| `POST` | `/api/v1/geoai/embed` | embedding 推理（含 cache 观测） | object |
| `POST` | `/api/v1/geoai/prompt-refine` | 候选精化（选定候选 → 内容寻址先验 → 重跑） | object |
| `GET` | `/api/v1/geoai/preview` | 栅格有界预览（PNG base64 + 地理元数据） | object |
| `GET` | `/api/v1/geoai/artifact-geojson` | 读取 DATA_DIR 内的 GeoJSON 产物（只读；面板消费候选/掩膜几何） | object |

### Agent Ops Cockpit

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/cockpit/health` | Cockpit Health | object |
| `GET` | `/api/v1/cockpit/missions` | List Missions | object |
| `GET` | `/api/v1/cockpit/missions/{mission_id}` | Mission Detail | object |
| `GET` | `/api/v1/cockpit/missions/{mission_id}/timeline` | Mission Timeline | object |
| `GET` | `/api/v1/cockpit/missions/{mission_id}/swarm` | Mission Swarm | object |
| `GET` | `/api/v1/cockpit/sessions/{session_id}/skill` | Session Skill | object |
| `GET` | `/api/v1/cockpit/sessions/{session_id}/evidence` | Session Evidence | object |
| `GET` | `/api/v1/cockpit/sessions/{session_id}/trace` | Session Trace | object |

### 本地地理数据

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/local-data/admin/{level}/boundary` | Get Admin Boundary | AdminBoundaryResponse |
| `GET` | `/api/v1/local-data/admin/children` | Get Admin Children | AdminChildrenResponse |
| `GET` | `/api/v1/local-data/osm/catalog` | Get Osm Catalog | OsmCatalogResponse |
| `GET` | `/api/v1/local-data/osm/features` | Get Osm Features | OsmFeaturesResponse |

### 性能遥测

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/metrics/digest` | Get Metrics Digest | object |

### Security Admin (V9)

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/admin/orgs/{org_id}/quota` | Get Org Quota | object |
| `PUT` | `/api/v1/admin/orgs/{org_id}/quota` | Set Org Quota | object |
| `GET` | `/api/v1/admin/orgs/{org_id}/quota/usage` | Get Org Quota Usage | object |
| `GET` | `/api/v1/admin/orgs/{org_id}/audit` | Query Org Audit | object |
| `GET` | `/api/v1/admin/audit` | Query Global Audit | object |

### StoryMap

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/storymap/compile` | Compile Storymap | StoryMapSpec |
| `POST` | `/api/v1/storymap/sessions/{session_id}/compile` | Compile Session Storymap | StoryMapSpec |
| `POST` | `/api/v1/storymap/export` | Export Storymap | object |
| `POST` | `/api/v1/storymap/sessions/{session_id}/spec` | Save Session Story Spec | object |
| `GET` | `/api/v1/storymap/sessions/{session_id}/spec` | Get Session Story Spec | StoryMapSpec |

### MapBrief

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/briefs/sessions/{session_id}/draft` | Create Brief Draft | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}` | Get Session Brief | object |
| `PATCH` | `/api/v1/briefs/sessions/{session_id}` | Patch Brief Meta | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/blocks` | Create Block | object |
| `PATCH` | `/api/v1/briefs/sessions/{session_id}/blocks/{block_id}` | Patch Block | object |
| `DELETE` | `/api/v1/briefs/sessions/{session_id}/blocks/{block_id}` | Remove Block | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/chapters` | Create Chapter | object |
| `PATCH` | `/api/v1/briefs/sessions/{session_id}/chapters/{chapter_id}` | Patch Chapter | object |
| `DELETE` | `/api/v1/briefs/sessions/{session_id}/chapters/{chapter_id}` | Remove Chapter | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/regenerate` | Regenerate Brief | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}/evidence/{fact_id}` | Inspect Evidence | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/preflight` | Run Brief Preflight | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/releases` | Freeze Release | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}/releases` | List Brief Releases | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}/releases/{release_id}/manifest` | Get Release Manifest | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}/releases/{release_id}/download` | Download Release Html | object |
| `GET` | `/api/v1/briefs/sessions/{session_id}/releases/{release_id}/facts.csv` | Download Release Csv | object |
| `POST` | `/api/v1/briefs/sessions/{session_id}/releases/{release_id}/share` | Share Release | object |
| `DELETE` | `/api/v1/briefs/sessions/{session_id}/releases/{release_id}/share` | Unshare Release | object |
| `GET` | `/api/v1/briefs/shared/{share_code}` | Shared Brief Info | object |
| `GET` | `/api/v1/briefs/shared/{share_code}/view` | Shared Brief View | object |

### Ramp Editor

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/api/v1/cartography/ramp-editor/classify` | Classify Values Endpoint | ClassifyResponse |
| `POST` | `/api/v1/cartography/ramp-editor/validate` | Validate Ramp Endpoint | ValidateResponse |
| `GET` | `/api/v1/cartography/ramp-editor/catalog` | Ramp Catalog Endpoint | RampCatalogResponse |
| `POST` | `/api/v1/cartography/ramp-editor/preview` | Preview Ramp Endpoint | RampEditorPreviewResponse |
| `GET` | `/api/v1/cartography/ramp-editor/templates` | List Ramp Templates | RampTemplateListResponse |
| `POST` | `/api/v1/cartography/ramp-editor/templates` | Create Ramp Template | RampTemplateCreateResponse |

### Project Exchange / 工程包交换

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/project-exchange/exports/{package_id}/receipt` | Export Receipt | ExportStatusResponse |
| `GET` | `/api/v1/project-exchange/jobs/{job_id}/export-receipt` | Export Receipt By Job | ExportStatusResponse |
| `GET` | `/api/v1/project-exchange/jobs/{job_id}/import-receipt` | Import Receipt By Job | ImportStatusResponse |
| `POST` | `/api/v1/project-exchange/packages/upload` | Upload Project Package | PackageUploadResponse |
| `POST` | `/api/v1/project-exchange/imports/inspect` | Import Inspect | ImportInspectResponse |
| `POST` | `/api/v1/project-exchange/imports/plan` | Import Plan | ImportPlanResponse |
| `POST` | `/api/v1/project-exchange/imports` | Submit Import Route | ImportSubmitResponse |
| `GET` | `/api/v1/project-exchange/imports/{import_id}/receipt` | Import Receipt | ImportStatusResponse |
| `POST` | `/api/v1/projects/{project_id}/exchange/inspect` | Inspect Project Exchange | ExchangeInspectionResponse |
| `POST` | `/api/v1/projects/{project_id}/exchange/plan` | Plan Project Exchange | ExchangePlanResponse |
| `POST` | `/api/v1/projects/{project_id}/exchange/export` | Export Project Package | ExportSubmitResponse |

### 生成文件目录 (GOAL-20261130-02)

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/files/sessions/{session_id}` | List Session Generated Files V2 | SessionGeneratedFilesPageResponse |
| `GET` | `/api/v1/files/detail` | Get Generated File Detail | GeneratedFileDetail |
| `POST` | `/api/v1/files/download-ticket` | Mint Download Ticket | DownloadTicketResponse |
| `GET` | `/api/v1/files/download` | Redeem Download Ticket | object |
| `POST` | `/api/v1/files/batch-collection` | Create Batch Collection | BatchCollectionResponse |
| `GET` | `/api/v1/files/batch-download` | Download Batch Archive | object |
| `GET` | `/api/v1/files/preview` | Preview Generated File | FilePreviewResponse |
| `GET` | `/api/v1/files/projects/{project_id}` | List Project Generated Files | SessionGeneratedFilesPageResponse |

### PI工具

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `POST` | `/pi-tools/execute` | Execute Tool | PiToolResponse |
| `POST` | `/pi-tools/interaction-resolve` | Resolve Interaction | object |

### Spatial Events

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/spatial-events/health` | Health | object |
| `GET` | `/api/v1/spatial-events/stats` | Stats | object |
| `GET` | `/api/v1/spatial-events/events` | List Events | object |
| `POST` | `/api/v1/spatial-events/events` | Ingest Event | object |
| `GET` | `/api/v1/spatial-events/events/{event_id}` | Get Event | object |
| `GET` | `/api/v1/spatial-events/watches` | List Watches | object |
| `POST` | `/api/v1/spatial-events/watches` | Upsert Watch | object |
| `GET` | `/api/v1/spatial-events/watches/{watch_id}` | Get Watch | object |
| `DELETE` | `/api/v1/spatial-events/watches/{watch_id}` | Delete Watch | object |
| `GET` | `/api/v1/spatial-events/fires` | List Fires | object |
| `POST` | `/api/v1/spatial-events/webhook` | Webhook | object |
| `POST` | `/api/v1/spatial-events/replay` | Replay | object |
| `POST` | `/api/v1/spatial-events/drain` | Drain | object |
| `GET` | `/api/v1/spatial-events/stream` | Stream | object |

### Harness Turn Journal

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/harness/turn-journal/{session_id}` | Get Turn Journal | object |
| `GET` | `/api/v1/harness/turn-journal/{session_id}/events` | List Turn Events | object |
| `GET` | `/api/v1/harness/turn-journal/{session_id}/stats` | Turn Journal Stats | object |

### Mission Portfolio

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/portfolio/summary` | Summary | object |
| `GET` | `/api/v1/portfolio/projects` | Projects | object |
| `GET` | `/api/v1/portfolio/projects/{project_id}` | Project Detail | object |

### API v2

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v2/lakehouse/objects/{data_object_id}` | Get Lakehouse Object | object |
| `POST` | `/api/v2/lakehouse/vector/scan` | Scan Lakehouse Vector | object |
| `POST` | `/api/v2/lakehouse/cubes` | Build Lakehouse Cube | object |
| `POST` | `/api/v2/lakehouse/cubes/window` | Read Lakehouse Cube Window | object |
| `POST` | `/api/v2/lakehouse/cubes/revise` | Revise Lakehouse Cube | object |
| `POST` | `/api/v2/lakehouse/objects/{data_object_id}/verify` | Verify Lakehouse Object | object |
| `POST` | `/api/v2/lakehouse/cubes/rs` | Build Rs Lakehouse Cube | object |
| `POST` | `/api/v2/lakehouse/cubes/labeled/window` | Read Lakehouse Labeled Window | object |
| `POST` | `/api/v2/lakehouse/publish` | Publish Lakehouse Objects | object |
| `POST` | `/api/v2/lakehouse/revoke` | Revoke Lakehouse Objects | object |
| `GET` | `/api/v2/lakehouse/catalog` | Search Lakehouse Catalog | object |
| `GET` | `/api/v2/lakehouse/catalog/stac` | Lakehouse Catalog Stac | object |
| `POST` | `/api/v2/lakehouse/objects/{data_object_id}/scrub` | Scrub Lakehouse Object | object |
| `POST` | `/api/v2/lakehouse/gc/plan` | Plan Lakehouse Gc | object |
| `POST` | `/api/v2/lakehouse/gc/execute` | Execute Lakehouse Gc | object |
| `GET` | `/api/v2/lakehouse/objects/{data_object_id}/lineage` | Get Lakehouse Object Lineage | object |
| `GET` | `/api/v2/lakehouse/projects/{project_id}/objects/{object_id}` | Get Project Lakehouse Object | object |
| `POST` | `/api/v2/lakehouse/datasets` | Create Lakehouse Dataset | object |
| `GET` | `/api/v2/lakehouse/datasets` | List Lakehouse Datasets | object |
| `GET` | `/api/v2/lakehouse/datasets/{dataset_id}` | Get Lakehouse Dataset | object |
| `GET` | `/api/v2/lakehouse/datasets/{dataset_id}/versions` | List Lakehouse Dataset Versions | object |
| `GET` | `/api/v2/lakehouse/datasets/{dataset_id}/versions/{version_id}` | Resolve Lakehouse Dataset Version | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/commit` | Commit Lakehouse Dataset Version | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/branches` | Create Lakehouse Dataset Branch | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/tags` | Create Lakehouse Dataset Tag | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/rollback` | Rollback Lakehouse Dataset | object |
| `GET` | `/api/v2/lakehouse/datasets/{dataset_id}/lineage` | Get Lakehouse Dataset Lineage | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/retention/plan` | Plan Lakehouse Dataset Retention | object |
| `POST` | `/api/v2/lakehouse/datasets/{dataset_id}/retention/execute` | Execute Lakehouse Dataset Retention | object |
| `POST` | `/api/v2/geocompute/plans/validate` | Validate Execution Plan | PlanValidateResponse |
| `POST` | `/api/v2/geocompute/plans/execute` | Execute Execution Plan | PlanExecuteResponse |
| `POST` | `/api/v2/geocompute/plans/runs` | Submit Execution Plan | PlanRunSubmitResponse |
| `GET` | `/api/v2/geocompute/runs` | List Execution Runs | RunsListResponse |
| `GET` | `/api/v2/geocompute/cluster/metrics` | Cluster Metrics | ClusterMetricsResponse |
| `GET` | `/api/v2/geocompute/runs/{run_id}` | Get Execution Run | RunDetailResponse |
| `POST` | `/api/v2/geocompute/plans/runs/{run_id}/cancel` | Cancel Execution Run | PlanRunCancelResponse |
| `POST` | `/api/v2/geocompute/runs/{run_id}/cancel` | Cancel Execution Run | RunCancelResponse |
| `GET` | `/api/v2/geocompute/runs/{run_id}/summary` | Get Execution Run Summary | RunSummaryResponse |
| `GET` | `/api/v2/geocompute/runs/{run_id}/events` | List Run Events | RunEventsResponse |
| `GET` | `/api/v2/geocompute/cluster/workers` | Cluster Workers | ClusterWorkersResponse |
| `GET` | `/api/v2/geocompute/cluster/runs/stuck` | Cluster Stuck Runs | ClusterStuckRunsResponse |
| `POST` | `/api/v2/geocompute/cluster/runs/{run_id}/reset` | Cluster Reset Run | ClusterRunResetResponse |
| `POST` | `/api/v2/geocompute/cluster/ledger/limits` | Cluster Set Ledger Limits | LedgerLimitsResponse |
| `POST` | `/api/v2/geocompute/plans/drift-check` | Drift Check | PlanDriftCheckResponse |
| `POST` | `/api/v2/workflow-runtime/packages/register` | Register Package | PackageRegisterResponse |
| `POST` | `/api/v2/workflow-runtime/packages/{package_id}/publish` | Publish Package | PackagePublishResponse |
| `GET` | `/api/v2/workflow-runtime/packages` | List Packages | PackageListResponse |
| `GET` | `/api/v2/workflow-runtime/packages/{package_id}/versions` | Package Versions | PackageVersionsResponse |
| `POST` | `/api/v2/workflow-runtime/instances` | Create Instance | InstanceCreateResponse |
| `GET` | `/api/v2/workflow-runtime/instances` | List Instances | InstanceListResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/run` | Run Instance | InstanceRunResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/cancel` | Cancel Instance | InstanceCancelResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/changes` | Apply Changes | InstanceChangesResponse |
| `GET` | `/api/v2/workflow-runtime/instances/{instance_id}` | Get Instance | InstanceDetailResponse |
| `GET` | `/api/v2/workflow-runtime/instances/{instance_id}/recompute-plan` | Dry Run Plan | RecomputePlanResponse |
| `GET` | `/api/v2/workflow-runtime/instances/{instance_id}/events` | Get Events | InstanceEventsResponse |
| `GET` | `/api/v2/workflow-runtime/instances/{instance_id}/nodes/{node_id}` | Get Node Detail | NodeDetailResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/nodes/{node_id}/retry` | Retry Node | NodeRetryResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/nodes/cancel` | Cancel Nodes | NodesCancelResponse |
| `POST` | `/api/v2/workflow-runtime/instances/{instance_id}/clone` | Clone Instance | InstanceCloneResponse |
| `GET` | `/api/v2/workflow-runtime/instances/{instance_id}/debug` | Debug Instance | InstanceDebugResponse |

### 静态文件

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/static/{file_path}` | Serve Static | object |

### 时序媒体交付 (G35)

| 方法 | 路径 | 说明 | 响应模型 |
|---|---|---|---|
| `GET` | `/api/v1/temporal-media/capabilities` | Get Capabilities | object |
| `POST` | `/api/v1/temporal-media/plan` | Post Plan | object |
| `POST` | `/api/v1/temporal-media/submit` | Post Submit | object |
| `GET` | `/api/v1/temporal-media/jobs` | Get Jobs | object |
| `GET` | `/api/v1/temporal-media/jobs/{job_id}` | Get Job Status | object |
| `DELETE` | `/api/v1/temporal-media/jobs/{job_id}` | Cancel Job | object |
| `GET` | `/api/v1/temporal-media/jobs/{job_id}/result` | Get Job Result | object |

_端点总数：1034（OpenAPI operations，不含流式豁免面外资源）_

<!-- END GENERATED:API-CATALOG -->
