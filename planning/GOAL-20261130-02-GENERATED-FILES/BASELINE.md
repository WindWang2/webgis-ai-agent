# BASELINE — GOAL-20261130-02-GENERATED-FILES

- 日期：2026-11-30（UTC）
- 基线 SHA（origin/master）：`316d8d1590c016150d586059d2f2f9ca004d6266`
- Pi vendor pin：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，与任务书一致）
- 分支：`zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z`
- Worktree：`/home/kevin/projects/webgis/webgis-generated-files-20261130T154936Z`
- Python：3.14.10（复用主 worktree `/home/kevin/projects/webgis/webgis-ai-agent/.venv`）
- Node：v24.21.0 / pnpm 可用 / gh 可用

## 去重对账（2026-11-30T15:49Z fetch）

- open PR：无（`gh pr list --state open` → []）
- open issue：无
- 近期合并 PR：#2310/#2309/#2308/#2307/#2306/#2305（dependabot）、#2304（GOAL-20261129-05 raster-cube，2026-11-30T14:21Z 合并）、#2303（GOAL-20261129-02 spatial-query）、#2302/#2301/#2300、#2299（docs showcase）
- 本批次其他线（GOAL-20261130-01/03/04/05）：仅发现线 01 本地 worktree `webgis-pi-capability-epoch-20261130T154817Z`（分支 `zcode/goal-pi-capability-epoch-20261130-20261130T154817Z`，本地未推送、无 open PR）。线 03/04/05 无远端分支、无 open PR。
- 结论：无重叠 open PR；`master` 上与本线直接相关的历史 = #2289（session files panel）、#2293（project exchange）、#2295/#2302（导出验收）、#2294（发布工作台）。#2289 的 `app/services/session_generated_files.py`（126 行）+ `frontend/components/chat/generated-files-panel.tsx` + `frontend/lib/api/generated-files.ts` + `frontend/lib/api/authenticated-download.ts` 是本线起点，不得重复造面板。

## 基线测试证据（同环境同命令）

```
命令：/home/kevin/projects/webgis/webgis-ai-agent/.venv/bin/python -m pytest tests/test_session_generated_files.py -q --no-cov
退出码 0；4 passed, 2 warnings in 5.33s
```

## 基线关键代码事实（复验于 316d8d1590）

- `app/services/session_generated_files.py`：L1 read-only docstring；L36-64 delivery members → GeneratedFileItem（id=`delivery:{job_id}:{member}`）；L67-111 exports（`export_storage.get_export_owner` 校验 owner ∈ {session:<sid>, user_id}，L90 signed URL 仅对文件实际存在时下发）+ reports（status=completed + path 校验）；L114-125 `list_generated_files`（owner_token 语义 = DeliveryActor.owner_token）。
- `app/api/routes/chat_session_views.py:42-55`：GET /chat/sessions/{id}/generated-files，`require_owned_session` + `get_current_user_optional` + `get_owner_token`；Cache-Control private no-store。
- `app/schemas/chat_schema.py:675-686`：`GeneratedFileItem{id,name,format,source∈{export,report,delivery},created_at,download_url}` + `SessionGeneratedFilesResponse{items}`。
- `frontend/lib/api/authenticated-download.ts`：isProtectedPath 限 4 类端点（export/download、reports download、georeferencing artifacts download、data-delivery jobs download）；`downloadWithAuth` = apiFetchBlob 全量 Blob → object URL。
- `app/services/export_storage.py`：EXPORT_OWNERS LRU 2048；`.owner` sidecar 原子写；`export_download_url`（session: 前缀 principal 才签名，ttl 3600）。
- `app/core/signing.py`：HMAC-SHA256 域分离 `webgis:static-url-signing:v1`，`{path}|{exp}`，常量时间比较；`signed_terrain_query` 是"绑定 owner_token 的能力 URL"既有先例。
- `app/api/routes/map.py:876-910`：GET /export/download/{filename}——basename 防穿越、fail-closed（owner 不可得 → 404）、signed 或 owner 匹配；FileResponse；inline 仅 png/jpg。
- OpenAPI 快照：`tests/quality/snapshots/openapi.json` 含 generated-files 端点（改动契约必须重新生成）。

## 未验证 / 待办

- [ ] producer 普查（进行中，Explore agent）
- [ ] 前端面板/下载链路普查（进行中，Explore agent）
- [ ] migration head 与 alembic 链
- [ ] Redis/Celery 在本机可用性
