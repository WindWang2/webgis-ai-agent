# DECISIONS — GOAL-20261129-05

D1（2026-11-30）**不另建 raster engine**：viewport 交付构建在既有 `read_session_cube_window/read_session_labeled_window`/`chunk_planner`/`RasterReader` 之上，新代码只有坐标换算、预算/回执、缓存、比较、冻结编排。ADR-0141 播放器、G39 采样、时态播放、tile/导出通道零改动。

D2（2026-11-30）**viewport 读取保持源分辨率为权威，降采样必须声明**：请求只允许 `source_exact`（索引窗口原样）或显式 `decimate{method ∈ nearest|bilinear|average, out_size}`（rasterio/zarr `out_shape` 机制）。分类变量强制 nearest。回执永远带 `decimated/method/out_shape`，杜绝「可视分辨率当源精度」。bbox CRS→cube CRS 只换算四至，不重投影数据；换算后 bbox 必须落在 cube CRS 有效域，反经线跨 ±180 typed 拒绝（诚实不支持优于错误结果；J4 记录）。

D3（2026-11-30）**units 走 additivity**：cube 契约现无 units；本线经 `write_labeled_cube(extra_attrs={"units": ...})` 通道在新构建的 cube 上声明 units，窗口回执 `units_declared: bool` + 值；既有 cube 无 units → `units_declared=false`，比较/导出如实降级（比较需显式 assume_compatible）。不回填改 V7/V8 schema 语义（避免动他线契约面）。

D4（2026-11-30）**数据/表达分层缓存**：缓存 key 只含数据身份（session/tenant scope、ref、cube fingerprint、bbox、crs、out_size、time、variables、resample），不含色阶/透明度等表达；表达（stretch/domain/palette）全部客户端。ref 失效钩子挂既有 `register_ref_invalidation_hook` 协议。字节有界（默认 96MB 可配 env），跨 session 不共享（session 域隔离键）。

D5（2026-11-30）**No Raster Push 红线**：活窗口 JSON 网格 + 客户端着色（gridToRgba 已支持显式 domain=锁色阶）。既有受控 tile/导出 fallback 仅在冻结产物（numeric_raster ref + raster_style）消费——那是 G20 已建立的受控通道，不是新截图系统。

D6（2026-11-30）**比较对齐红线**：同 cube 内 A/B 时相天然对齐（同一 transform）；跨 cube 只接受 `cube_schema.require_aligned`（labeled 投影）通过的对；V6 两 cube 无对齐入口 → typed 拒绝 `GRIDS_NOT_ALIGNED`（提示先经既有 revise/重建通道）。错位像元永不相减。

D7（2026-11-30）**冻结 = 物化派生 ref + 既有表达契约**：比较/窗口结果物化为有界 GTiff→numeric_raster ref→`UpsertLayerIntent`+raster_style（G20 既有管线）；导出走 raster_authoring snapshot（同 LUT 图例）。不新建导出器。幂等键 mutation_id；重复 freeze 同 mutation_id → 同层（幂等），新 mutation_id → 新层（用户显式动作）。

D8（2026-11-30）**Pi 工具面命名**：`webgis_cube_window_*`（describe/open/slice/series/compare/freeze），domains=["raster","lakehouse"]，全部 `result_size_policy=inline_small` + bounded summary + ref；deferred 资格按既有 pi_tool_spec 预算自动判定，不扩默认工具面。

D9（2026-11-30）**视口事件**：优先复用既有感知/地图通道（感知上报链已有 camera 报告）；若需前端→面板通道，以最小 hook 广播（同 publishMapClick 模式）实现，不改 ADR-0057「pan/zoom 非 mutation」语义——活窗口视口是**数据交付**不是地图意图。

D10（2026-11-30）**lint 基线策略**：master 26 个 ruff 错误为跨线既有债务；本线修复且仅修复本线所有权文件内错误（raster_tile_service.py F401 顺带）；tests/** 20 个不动（他线文件）。最终门禁以「本线 diff 零新增 lint + 所有权文件内清理」为准，仓库级绿不承诺（0307 编号冲突等在途 PR 间问题另记协调点）。

## 附录：能力现状文件:行证据（探索期实测，BASE_SHA）

- `app/services/lakehouse/cube_service.py:256-336` read_session_cube_window（索引切片+8M cells 闸）
- `app/services/lakehouse/cube_service.py:538-626` read_session_labeled_window（标签/bbox/index_slices+selection_plan）
- `app/services/lakehouse/cube_schema.py:194-392` validate_labeled_schema 投影（无 units）
- `app/services/lakehouse/cube_schema.py:452+` require_aligned
- `app/services/lakehouse/cube_store.py:239/515/680` read_cube_window/read_labeled_window/fork_cube_revision
- `app/services/lakehouse/chunk_planner.py:54` plan_chunks
- `app/services/raster_authoring/service.py:103-134,209-250` receipt/commit_expression
- `app/services/raster_authoring/source.py:309` resolve_source（owner 闸/双指纹）
- `app/services/raster_authoring/publication_window.py:106` render_publication_window（stat 冻结窗口）
- `app/services/raster_tile_service.py:395,586-599` XYZ 渲染（GDAL overview 隐式咨询）
- `app/tools/raster_sampling_tools.py:91-450` G39 工具（durable/preview/results 模式）
- `app/tools/temporal_view_tools.py:24-270` 时态视图工具（矢量帧）
- `frontend/lib/map-kit/raster-timeline.ts:16-150` LruCache/createTimelineLoader（无 UI 消费者）
- `frontend/lib/map-kit/raster-canvas.ts:79-230` bandStats/gridToRgba(domain)/gridToRasterSource
- `frontend/lib/raster-authoring/state.ts:104-115` probeSeq 过期丢弃范式
- `frontend/components/sidebar/lakehouse/query-pane.tsx:53-95` AbortController 单飞（无 debounce/seq）
- `frontend/lib/api/lakehouse.ts:155-300` CubeWindowRequest/Result、LabeledWindowRequest/Result
- `frontend/components/map/map-panel.tsx:1300` publishMapClick 通道
