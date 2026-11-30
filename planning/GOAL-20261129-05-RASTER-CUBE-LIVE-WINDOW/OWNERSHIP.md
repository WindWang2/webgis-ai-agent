# OWNERSHIP — GOAL-20261129-05（05 线：栅格 cube 活窗口）

原则：共享文件只做**最小加性接线**（append 单行/单分支），不重排、不格式化既有内容；新能力全部落在新文件。

## 本线独占（新增文件为主）

- `app/services/lakehouse/cube_window.py`（新增）：viewport request/receipt/读取 adapter（WP1/WP2 核心）
- `app/services/lakehouse/cube_compare.py`（新增）：跨时相/变量定量比较（WP3）
- `app/services/lakehouse/cube_freeze.py`（新增）：窗口/比较成果物化 ref + MapSpec/快照冻结（WP4）
- `app/api/routes/cube_window.py`（新增）：`/api/v1/cube-window/*` 路由（挂载只加 main.py 一行）
- `app/schemas/cube_window_schema.py`（新增）：请求/回执 schema
- `app/tools/cube_window_tools.py`（新增）：Pi 工具族（WP5）
- `frontend/lib/raster-authoring/cube-window.ts`（新增）：视口客户端（debounce/abort/seq/prefetch/LRU）
- `frontend/lib/api/cube-window.ts`（新增）：typed API client
- `frontend/lib/map-kit/cube-live-layer.ts`（新增）：活图层状态/帧选择/锁色阶
- `frontend/components/sidebar/lakehouse/live-window-panel.tsx`（新增）：活窗口面板（含比较/冻结 UI）
- `frontend/components/map/`下如需视口广播：新 hook 文件（消费既有感知通道，避免大改 map-panel）
- 对应测试：`tests/unit/lakehouse_cube_window/`、`tests/cube_window_journeys/`、`frontend` colocated tests、`frontend/e2e/j31-cube-live-window.journey.ts` 等

## 本线必要接线（共享文件，最小 append）

- `app/main.py`：1–2 行（新 router include）
- `app/tools/__init__.py`：1 行（工具注册入口 append，遵循既有表格式）
- `app/services/lakehouse/cube_store.py`：如需在 read 路径暴露「实际触达 chunk 数/字节」证据的最小加性函数（不改既有函数语义）；若可经 chunk_planner 组合实现则**零改动**
- `frontend/lib/store/hud-types.ts` / `nav-rail.tsx` / `workbenchSlice.ts` / `context-panel.tsx`：无新增 tab（活窗口挂既有「数据湖」子页签）→ 预计零改动；若确需再评估
- `frontend/components/map/map-panel.tsx`：如既有感知通道无 moveend 暴露，最小 append 一个视口广播（复用 publishMapClick 模式，单点 hook）
- `frontend/messages/{en-US,zh-CN}/lakehouse.json`：新增 key（i18n 根文件为共享面，只 append）
- `tests/` journey registry：按既有 registry append
- 文档：`docs/adr/0312-cube-live-window-viewport.md`（新文件）、README 路线段落最小更新（若既有措辞已覆盖则不动）

## 仅消费（只读调用，不修改）

- `app/services/lakehouse/`：cube_service（read_session_cube_window/read_session_labeled_window）、cube_store（read_cube_window/read_labeled_window）、chunk_planner、xarray_adapter、rs_cube（含 descriptor 投影）
- `app/lib/geo_raster/`：reader/chunk/cog/zarr/fingerprint/env/remote
- `app/services/raster_authoring/`：contract/delivery/source/snapshot/render/probe/budgets/publication_window（公开函数）
- `app/services/raster_tile_service.py`：仅消费公开渲染/缓存接口；本线如有必要接线须有界（F401 修复属 lint 债务清理，随本线首 commit 顺带）
- `app/tools/`：rs_cube_tools、raster_sampling_tools、temporal_view_tools（不重写其实现）
- MapSpec/legend/publication：mapspec lifecycle/CAS、legend_spec、frame_products、publication_bindings 既有接口
- ToolRegistry/ToolDispatchService、durable jobs（submit_durable_job）、session refs/owner token、SSE 感知通道

## 禁入（他线所有权）

- Pi host/turn-context/vendor（01 线）；持久空间查询视图（02 线）；network 时变（03 线）；制图验收/成图反馈核心（04 线，含 mixed_map_export 渐变断言修复）
- 既有 raster 算子/数据湖核心语义/采样算法/时态播放引擎/地理计算分区/通用查询/Pi 验收核心
- tests/** 他线测试文件的 lint 债务（20 个共享 lint 错误不动）
