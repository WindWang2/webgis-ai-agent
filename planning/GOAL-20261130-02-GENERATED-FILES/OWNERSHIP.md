# OWNERSHIP — GOAL-20261130-02-GENERATED-FILES

## 本线独占主责（唯一写者：主 Agent，或明确分配写入范围的子 Agent）

| 区域 | 文件/目录 | 说明 |
|---|---|---|
| 会话生成文件目录服务 | `app/services/session_generated_files.py` | 扩展为生命周期投影，保持 read-only 聚合语义 |
| 生成文件 API | `app/api/routes/chat_session_views.py`（generated-files 端点）+ 新增本线专用 route 模块 | 分页/过滤/详情/预览/批量收取 |
| schema | `app/schemas/chat_schema.py`（GeneratedFileItem 向后兼容）+ 新 schema 文件 | additive 字段 |
| 安全下载传输 | `frontend/lib/api/authenticated-download.ts` + 后端下载端点的最小增强 | 与其他调用方兼容 |
| export_storage 接缝最小变更 | `app/services/export_storage.py` | checksum/evidence 缓存等，仅 additive |
| 前端面板 | `frontend/components/chat/generated-files-panel.tsx` + `frontend/lib/api/generated-files.ts` | 延续 #2289，不重复造面板 |
| 文件交付生命周期 | 新增 `app/services/generated_files/` 子模块 | 状态投影/evidence/batch |
| Agent 工具 | `app/tools/`（本线新增文件工具，走既有 ToolRegistry） | refs-only |

## 只读消费（不修改）

- `app/services/data_delivery/**`（03 线也只读消费其数据面；本线不写其运行时）
- `app/services/report_service.py`、`app/models/report.py`
- `app/services/artifact_registry.py`（只调用其公开 API；如需最小 additive 变更需先核对其他线无冲突）
- MapSpec/export lineage（#2295/#2302 产物，04 线主责 print-layout）
- durable jobs 运行时（05 线主责批量父层）
- `vendor/pi`、Pi host（01 线主责）
- 属性表/feature pagination（03 线主责）

## 共享文件接线纪律（append-only / 最小兼容）

- `app/main.py`：仅 additive route include
- `app/tools/__init__.py`：仅 additive 注册
- `app/schemas/chat_schema.py`：GeneratedFileItem 仅 additive 可选字段
- `docs/api-docs.md` + OpenAPI 快照：重新生成，不手改
- migration：head 动态检测后 append，单头；本线预计需要新表（generated file lifecycle metadata），命名避开其他线（当前 head 需在实施时复检）
- frontend shell/i18n：仅 additive key（zh-CN/en-US 同步）

## 五线边界表（摘自任务书）

| 线 | 唯一主责 | 本线关系 |
|---|---|---|
| 01 | Pi host、动态工具/skill 生效与权限代际 | 本线 Agent 工具走既有 ToolRegistry/DispatchService，不要求 01 改 host |
| 02（本线） | 文件目录/交付状态/下载传输/成果 UI | — |
| 03 | 属性表、feature pagination/selection | data delivery 由本线主责下载面，03 只读消费 |
| 04 | print-layout 纸面操作与作者 context | 地图文件生成格式属 04；本线只做已生成文件的管理/交付 |
| 05 | 有界参数批次父层 | 本线读取其子成果的既有注册，不写其运行时 |
