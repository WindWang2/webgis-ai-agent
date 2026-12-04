# WP01 — 成果生产者清单（真实代码 + 真实输出，2026-12-01 基线 bdda4a03c）

| Producer | 权威（file:symbol） | owner/session/project | 稳定 ID | 字节位置 | 证据（digest/size） | 预览 | 下载路由 | 目录接入 |
|---|---|---|---|---|---|---|---|---|
| export（地图导出 PNG/PDF/SVG/GIF/APNG/ZIP/GeoJSON/CSV/TIFF） | `artifact_registry.list_artifacts`（session ref: artifacts）+ `export_storage` sidecar | owner = `user_id` 或 `session:{sid}`（map.py `_export_principal`） | `ref:export/{filename}`（charset 白名单，点号拒绝） | `DATA_DIR/exports/{filename}` | 列表 stat；detail 预算内 sha | image/pdf/text/geo | `GET /export/download/{filename}`（Bearer/签名 URL） | ✅ #2311（`ref` kind） |
| report（专题报告 PDF/HTML/MD） | `reports` 表 | 会话属主（verify_session_owner） | `report:{id}` | reports 目录（`REPORT_DIR`，路径校验） | `file_size` + stat | pdf/text | `/reports/{id}/download` | ✅ #2311 |
| data-delivery（CSV/GeoJSON/GPKG/Shapefile ZIP/FlatGeobuf/GeoParquet） | `AnalysisTask(task_type=data_delivery)` + receipt（`data_delivery.store`） | 四链（creator/session/project/org） | `delivery:{job}:{member}` | `final_dir(delivery_id)/{member}` | receipt sha256/bytes（producer_receipt） | text/geo | `/data-delivery/jobs/{id}/download?member=` | ✅ #2311 |
| georef（GeoTIFF） | georef `state.json`（session plans） | 会话属主 | `georef:{artifact_id}` | state `file_path` | state sha256/byte_size（state_sha256） | geo | `/georeferencing/artifacts/{id}/download?session_id=`（兑换前 sha 复验） | ✅ #2311 |
| brief（HTML + facts CSV，CAS blob） | `map_brief_releases` 表 | 会话属主（conversation_id） | `brief:{release_id}[:facts]` | BlobStore CAS（无本地 path） | 无（诚实 none） | text | `/chat/sessions/{sid}/releases/{rid}/download` / `facts.csv` | ✅ #2311（CAS 特判） |
| **atlas（图册 PDF + manifest）** | `AnalysisTask(task_type=atlas_export).result_summary.artifacts`（`atlas_batch/executor.py:596`） | creator_id（登录必需，submit 401 匿名）；session_id | **新增** `atlas:{job}`（组）/ `atlas:{job}:pdf|manifest` | `DATA_DIR/exports/atlas_{job}_{stamp}.pdf|.manifest.json`（**点号 stem**） | PDF/manifest 无 producer sha → stat；detail 预算内 sha；manifest 每页 `product_manifest_digest` | manifest→结构化摘要；pdf 仅下载 | PDF：既有 `ref:export/*`（台账）+ `/export/download/`；manifest：本线票据通道 | ✅ 本线（producers.py；PDF alias 去重） |
| **temporal（时序动画 GIF/APNG + manifest + frames ZIP）** | `temporal_media.store` 文件系统 state（`DATA_DIR/exports/temporal_media/{principal24}/{job}/state.json`） | principal = `session:{sid}`（无 user 归属） | **新增** `temporal:{job}`（组）/ `temporal:{job}:animation|manifest|evidence` | `DATA_DIR/exports/temporal_media_{job24}_{stem}_{hex}.{ext}`（publish_bytes 原子发布 + sidecar） | publish manifest `checksum: sha256:…` + bytes（producer_receipt） | 仅下载（GIF/APNG 可 inline 白名单，mp4 attachment） | 发布时签名 URL `/export/download/`；本线票据通道 | ✅ 本线（`preview_*` 目录排除；取消不可下载） |
| **batch（参数化批量分析：组 + child 产物）** | `AnalysisTask(task_type=batch_production).result_summary.batch.summary_ref` → `session_data_manager` ref（全量 receipts，`output_refs` ≤8/child） | owner_scope（hashed）+ session；job.project_id | **新增** `batch:{job}`（组）/ `batch:{job}:{idx}`（有序 receipts 成员） | child：`ref:raster/*` → `BASE_STORAGE_DIR/{child_session}/raster/{id}.png`；`ref:export/*` → exports 根 | 成员 detail 预算内 sha；其余 ref 族不投影（诚实） | 成员图/列表展开 | raster → 本线票据；export → 既有签名 URL | ✅ 本线（+项目范围行） |
| publication（已发布只读地图） | `MapPublication` 行 + `publications/{id}/snapshot.json` + layers | creator/org/owner_token + share_code 读者面 | `product_id` + `version`（唯一约束） | `DATA_DIR/publications/…` | 无文件级 sha（DB 权威） | reader 地图面（独立 UI） | `/shared/{share_code}/…`（自带读者路由） | ⏸ 未接目录 — 读者面已是产品化只读发布，不属"下载成果"边界（记录为现状） |
| map series / print layout（系列成图） | `CartographyMapSeries` + series_production manifest；成员经 mixed export 落 exports | `series:{member_id}` sidecar（**异形 owner 语法**） | member artifact `{fmt, filename, checksum, bytes_size}` | exports 根（`.manifest.json` 兄弟文件，点号） | manifest checksum/bytes | 仅下载 | 无独立目录入口（series-production 作业） | ⏸ 未接目录 — owner 语法 `series:` 不在既有目录授权口径内；记录为后续线（不擅放宽） |
| project exchange（可编辑工程包） | `artifact_registry` 行 `artifact_type=project_package`（`ref:export/*.wgproject.zip`） | user/session | 行 id（`_EXPORT_NAME_RE` 拒绝 `.wgproject.zip` → 台账行不可解析，既有缺口） | `DATA_DIR/exports/wgproject-*.zip` | `zip_sha` 在 metadata | 仅下载 | 设计上走包路由 | ⏸ 既有缺口（点号 stem），本线不动 exchange 主权；记录 |
| workflow/model/analysis artifacts（`ref:raster/*` 等） | `artifact_registry` ref 族（raster/fabric-parquet/fabric-cog/cube） | 会话存储 | `ref:raster/{id}` 等 | `DATA_DIR/{sid}/raster/{id}.png` 等 | 视族而定 | 部分 | 各自路由（非文件中心语义） | ⏸ 不在本线 3 个必须 producer 内；batch child 已消费 raster 族 |

## 未物化 / 不可冒充

- session_data_manager 内的 in-memory/LRU ref（如 `batch_summary` 全量
  receipts）：只作为**权威元数据**读取（成员解析），不冒充可下载文件；
  TTL 过期后成员诚实缺席。
- brief 的 CAS blob：无本地 path → 兑换时以 CAS digest 读（`_brief_release_payload`）。

## 结论

- 本线接入：**atlas / temporal / batch**（三类真实生产者，均有真实字节 +
  独立 sha/size 证据链）；PDF/manifest 点号 stem 用新 kind 身份消化，
  不走 `_EXPORT_NAME_RE` 放宽（不改血缘/GC 语义）。
- 排除项（如实记录、不重做）：publication 读者面、map series（异形 owner）、
  project exchange（既有 `.wgproject.zip` 缺口属 exchange 主权）、
  泛 workflow ref 族（非文件语义；batch child 已消费其磁盘态子集）。
