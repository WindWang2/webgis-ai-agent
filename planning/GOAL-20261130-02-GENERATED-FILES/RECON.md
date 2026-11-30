# RECON — GOAL-20261130-02-GENERATED-FILES（基线 316d8d1590，2026-11-30）

## 1. Producer → 权威 → 字节 → 下载 矩阵

| producer | 物理位置 | 权威注册 | 下载端点 | 会话目录可见 | 认证 | Range |
|---|---|---|---|---|---|---|
| 地图导出 PNG/JPG/SVG/PDF（POST /export, /export/pdf, /export/mixed） | `DATA_DIR/exports/` | artifact ledger `ref:export/{filename}`（export_lineage.py:38,227）+ `.owner` sidecar | GET /export/download/{filename}（map.py:876-910） | ✅（#2289） | bearer 或签名 URL（session: principal，ttl 3600）；fail-closed | FileResponse（starlette 1.10 自动 206/416/ETag） |
| GeoJSON 导出（map.py:925-963） | exports | **无 ledger（_EXPORT_NAME_RE 拒 .geojson）** | 同上 | ❌ 漏点 | bearer/owner | 同上 |
| 时序动画 APNG/GIF/逐帧 ZIP（temporal_media/store.py:317-323） | exports + .owner | **无 ledger（.gif/.zip 拒）** | /export/download | ❌ 漏点 | 同上 | 同上 |
| 批量图册（atlas_batch/executor.py:114 worker 直写 .owner） | exports | pdf 可注册；manifest ZIP 拒 | /export/download | 部分 | 同上 | 同上 |
| 报告 PDF/HTML/MD（report_service.py:353-455） | `DATA_DIR/reports/<uuid>.<ext>` | reports 表（status pending/processing/completed/failed; file_path; file_size） | GET /reports/{id}/download（report.py:228-252） | ✅ | 必 bearer + verify_session_owner | FileResponse |
| 数据交付（G18）geojson/gpkg/geoparquet/csv/shapefile_zip | `DATA_DIR/data-delivery/{delivery_id}/`（staging→os.replace 原子发布，store.py:70-85） | receipt.json（下载事实源，service.py:1295-1355）+ DurableJob 行 + `ref:delivery/{id}` 台账 + 可选 project artifacts 表 | GET /data-delivery/jobs/{id}/download?member=（data_delivery.py:164-189） | ✅ 仅 completed | bearer/owner-token 四链（creator/owner/session/project）+ 成员白名单；anonymous 哨兵 401 | FileResponse |
| 地理配准 GeoTIFF（G48） | `georef_session_dir(session_id)` | georef state.json artifact 记录（含 sha256）+ session raster ref + artifact_registry（numeric_raster） | GET /georeferencing/artifacts/{id}/download?session_id=（georeferencing.py:487-504） | ❌ 漏点 | require_owned_session；下载前 sha256 复验（service.py:885-892） | FileResponse |
| 工程包交换 ZIP（project_exchange/exporter.py:916-923） | exports（复用导出链） | receipt @ `DATA_DIR/project-packages/{id}/receipt.json`；**.zip 不入 ledger** | /export/download（download_path） | ❌ 漏点 | 同 export | 同上 |
| Brief 专报 + facts.csv（brief.py:490-532） | （service 内） | brief service | GET /chat/sessions/{sid}/releases/{rid}/download 与 /facts.csv | ❌ 漏点 | require_owned_session | **Response(content=data) 全量内存 — 需修** |
| 分析工具附带 ref：raster PNG / fabric-parquet / cube / cog | 会话目录 | artifact_registry（ref:raster 等） | raster 走签名查询（raster.py:85-108）；parquet 等无下载端点 | ❌（属于数据面非"成品文件"） | 签名 24h / owner | FileResponse |
| 浏览器 Blob-only：map-kit exporter 本地保存、sketch GeoJSON、storymap export POST 直返 | 仅浏览器 | 无 | 无 | ❌ | — | — → typed local-only disclosure |

## 2. 权威机制细节

- **export_storage**：`EXPORT_OWNERS` LRU(2048) + `.owner` sidecar 原子写（fsync→os.replace）；`export_download_url` 仅 `session:` principal 签名；签名 = HMAC-SHA256 `{path}|{exp}`，域分离 `webgis:static-url-signing:v1`（signing.py:21）；map.py 写 sidecar 失败→删成品+503（map.py:124-130）。
- **artifact_registry**：状态 valid/stale/expired/superseded/failed（:51-55）；`_EXPORT_NAME_RE = ^[A-Za-z0-9][A-Za-z0-9_-]*\.(png|jpg|jpeg|svg|pdf)$`（:336）——**白名单挡住真实可下载格式（geojson/zip/gif/apng/tif）进台账 = 归档漏点根因**；GC `collect_orphan_refs` 保护 ref:export/* 永不 unlink；幂等 upsert + 同 capability 自动 superseded + 复活验尸；TTL 取 session_data DATA_TTL；metadata ≤24 键。
- **durable jobs**：JobStatus pending→queued→running→(cancelling)→completed/cancelled/failed/stale（jobs/lifecycle.py:33-43）；终态不可逆；cancelling 不能→completed；晚到 success 不覆盖 cancelled（data_delivery service.py:697-712）；进度写 DurableJobStore.progress，**无 job SSE**——前端 3s 轮询 /tasks/jobs（task.py:204）。
- **SSE**：chat POST /chat/stream（Last-Event-ID 续传）、spatial-events、explorer——均业务专用；无通用事件总线（不许新开）。
- **会话所有权**：Conversation.user_id nullable；owner_token 存 SHA-256 digest（OwnerTokenColumn），原始 token 仅 X-Session-Token 头证明；verify_session_owner 404 不泄漏存在性；get_current_user_optional 失败→`{"user_id":"anonymous"}` 哨兵（data_delivery 路由特判）。
- **delivery 授权四链**：creator/owner_token/session-write/project（service.py:1091-1119）。
- **project artifacts**：`artifacts` + `artifact_revisions`（不可变修订+content_sha256）+ `artifact_lineages`；GET /projects/{id}/artifacts → Page[ArtifactSummary]（project.py:331-347）；下载无端点（前端降级为引用+校验和复制）；data_delivery 可把成果登记为 project artifact（source_resolver.py:582-652 反向读取）。

## 3. 分页与合同

- 唯一 helper：`app/schemas/pagination.py` `Page[T]` + `clamp_pagination`（limit∈[1,200] 默认 50，offset）。
- cursor 先例：spatial_events `after_id`。
- OpenAPI 快照：tests/quality/snapshots/openapi.json + api_contract_fields.json（改动必须再生）。

## 4. 测试基础设施

- tests/test_session_generated_files.py：独立 FastAPI app + dependency_overrides 假身份（X-Test-User / X-Session-Token）+ sqlite 双引擎 + `monkeypatch settings.DATA_DIR=tmp_path` + 共享 receipts OrderedDict。
- tests/delivery/conftest.py：`USE_REDIS=false`、`CELERY_BROKER_URL=memory://`；`run_job_to_completion` await `_ACTIVE_RUNNERS[job_id]`。
- tests/test_map_export_download_auth.py：patch `export_paths.exports_root` per-test tmp_path。
- 前端：vitest jsdom（generated-files-panel 8 例 + generated-files 6 例 + authenticated-download 测试）；Playwright journeys `**/*.journey.ts`，E2E_MODE=mock 有全 API stub。

## 5. 本线缺陷/漏点清单（实证）

1. `_EXPORT_NAME_RE` 白名单挡 geojson/zip/gif/apng/tif → 这些真实成品无法入台账（新文件亦然）→ 面板永不可见。
2. GeoJSON 导出路由不调 record_export_lineage（map.py:925-963）。
3. brief 下载全量读内存（brief.py:490-532 `Response(content=data)`）。
4. georeferencing artifacts / brief releases / 工程包 ZIP / 时序动画不在会话目录。
5. delivery jobs 非完成态完全不可见（面板只有 ready 文件，生成中/失败/取消不可见）。
6. report pending 态：`report:{id}` 有条目但 download_url=None（合理），但 delivery 无对应 pending 投影。
7. GeneratedFileItem 无 size/status/media_type/evidence → 前端无从展示生成状态与大小。
8. 匿名会话无法原生下载 delivery/report/georef/brief（无签名机制，owner_token 在 header）。
9. 前端下载全部全量 Blob（apiFetchBlob→response.blob()）→ 大文件 OOM 风险。
10. 面板一次只能下载一个文件，无批量收取。

## 6. 边界确认

- `isProtectedPath` 白名单（authenticated-download.ts:17-33）需随新票据端点扩展。
- brief.py 的下载端点修复属于"安全下载传输与其他调用方兼容"（本线所有权）；brief 业务面只读消费。
- artifact_registry `_EXPORT_NAME_RE` 扩展 = "producer 注册接缝的最小变更"（本线所有权），additive + 回归测试。
