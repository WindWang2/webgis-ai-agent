# BASELINE — GOAL-20261129-05 多维栅格动态窗口、跨时相定量探查与制图 Harness

## 启动审计（2026-11-30 UTC 补记：任务于 2026-11-29T16:41 UTC 启动）

- 目标仓库：`https://github.com/WindWang2/webgis-ai-agent`（origin 已确认）
- 参考快照 master：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（#2299 merge）
- 实际 `origin/master`（fetch --prune 后）：`5c3d95a4f9e94f…` — 与快照一致
- vendor/pi gitlink：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（Pi v1.7.0，vendor 内 commit `feat(pi): upgrade vendor pin to v1.7.0`）
- 本任务 worktree：`/home/kevin/projects/webgis/webgis-raster-cube-live-window-20261129T164158Z`（本机快捷路径 `/home/kevin/wt05`）
- 本任务分支：`zcode/goal-raster-cube-live-window-20261129-20261129T164158Z`（基于 origin/master）
- BASE_SHA = `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`
- 环境：CachyOS kernel 7.3.6-1, python 3.12.15（uv venv `--python 3.12`），node v24.21.0，pnpm 10.34.9，ruff==0.16.8（与 CI 钉版一致），pytest 9.2.0
- 依赖：`requirements.lock`（uv pip sync）+ `requirements-dev.txt`（pytest/mypy/pytest-xdist 等）。pyarrow 不在任何 requirements 文件中（G39 采样域惰性可选依赖）

## PR 审计与去重（gh 实测）

- 开放 PR：#2301（01 线 Pi 上下文连续性）、#2300（03 线时变网络）。均与本线（05 栅格 cube 窗口）无文件交集（02 线空间查询视图、04 线制图验收尚无 PR，但 worktree 在）。
- 历史合并：#2292 轨迹、#2291 抽样、#2296 exact partition、#2297 view history、#2298 Pi v1.7.0、#2299 showcase。无任何已合并/进行中的「cube 活窗口」交付 —— 本线无重复。
- ADR 编号占用（启动时实测）：master 已有 0307-pi-v170；#2300 占 `0307-temporal-network-accessibility`；#2301 占 `0308-pi-continuation-checkpoint-harness` + `0309-moving-object-trajectory-events`；02 线 worktree 占 `0308-project-package-exchange` + `0309-spatial-query-views`；04 线尚未占号。
- **PR 前刷新（2026-11-30）**：01–04 线 PR 全部合并（#2300–#2303），origin/master 前进至 `3e39658b2`；新 master ADR 占至 **0311**（02 线 spatial-query-views 重编号占用）——本线由 0311 **改号 0312**（`e17e78431`）。

## 能力现状判定（implemented / partial / absent —— 文件:行证据见 DECISIONS.md 附录）

| 能力 | 状态 | 证据 |
|---|---|---|
| ADR-0141 cube explorer UI + JSON window canvas 上图 | implemented | `frontend/components/sidebar/lakehouse/query-pane.tsx`、`raster-canvas.gridToRasterSource` |
| raster timeline lazy LRU/预取/丢帧原语 | implemented（**无 UI 消费者**，loader 仅测试引用） | `frontend/lib/map-kit/raster-timeline.ts:73-131` |
| 客户端动态拉伸 | implemented | `raster-stretch.ts`（server-parity，无 UI 消费者）+ `raster-canvas.gridToRgba` |
| cube descriptor/对齐/时序特征 | implemented | `app/services/lakehouse/cube_schema.py:194-392`、`rs_cube.py`、`rs_cube_tools.py` |
| G39 采样 point/line preview/execute/results | implemented | `app/services/raster_sampling/`、REST `/api/v1/raster-sampling` |
| temporal view seek/play/compare | implemented（矢量帧，非栅格 cube 帧差） | `app/tools/temporal_view_tools.py`、`gis_harness/temporal_products/` |
| **viewport 驱动的有界窗口请求 + typed receipt** | **absent** | 无统一请求类型；labeled bbox 需 cube 原生坐标；窗口响应无 receipt |
| **cube 单位（units）契约** | **absent** | cube_schema 投影无 units 字段；write_labeled_cube 仅有 extra_attrs 通道 |
| **cube 窗口读取缓存层** | **absent** | raster_authoring/tile 服务各有缓存；cube 读无 |
| **zarr cube overview/降采样声明式读取** | **absent**（GDAL COG 侧隐式有） | zarr 无金字塔；无 out_shape 声明通道 |
| **跨时相/变量差分服务** | **absent** | 无服务/工具；`require_aligned` 仅 labeled 投影间 |
| **派生栅格注册为 session ref → MapSpec** | **absent** | numeric_raster 源只接受既有 ref；无派生注册通道 |
| **lakehouse cube 的 Pi 工具** | **absent** | `app/tools` 无 cube 工具；build/window/labeled-window 仅 REST 可达 |
| 反经线处理 | absent（全栅格栈，typed 拒绝可接受） | grep 无命中 |

## 基线既有失败（BASE_SHA 实测，全部未改码状态下）

1. **ruff repo-wide：26 errors**（`ruff check app/ tests/ scripts/ main.py manage.py`，0.16.8）：
   - `app/services/lakehouse/rs_cube.py` E741×5（歧义变量名 `l`）— 本线邻域（lakehouse）
   - `app/services/raster_tile_service.py:28` F401（未用 import）— 本线所有权文件
   - 其余 20 个全在 tests/**（F401/F841，多线历史累积）— 跨线共享债务
   - CI lint lane 在 master 为红（#2299 披露复验属实）。本线承诺：**不新增任何 lint 错误**；修复本线所有权文件内的（raster_tile_service F401）；tests/** 共享债务不动（避免跨线冲突）。
2. **scoped pytest（本线五域）：18 failed + 6 errors / 185 passed / 1 skipped**（146s）：
   - `tests/raster_sampling/test_service_journeys.py` 14 failed + `test_api_routes.py` 6 errors + `test_publish_and_tools.py` 1 failed → 根因：**pyarrow 不在安装面**（`app/services/raster_sampling/publish.py:65-69` typed 降级，CI 同环境同失败）。G39 域，非本线修复对象。
   - `tests/unit/raster_authoring/test_mixed_map_export_service.py::test_png_real_rasterization` → 根因：版面敏感像素采样断言（画布 25%/75% 固定点 viridis 通道差仅 9<40；测试注释自认「角采样不可靠——纵横比拟合留白属正常」）。制图导出域归 04 线验收修复，本线不动。
   - 其余 raster_authoring / rs_cube / lakehouse cube / raster_tile_service 全绿。
3. **manifest strict：14 条 capability_id_dangling**（启动 RuntimeManifest fatal：`webgis_scenario_*`→gis_scenario_harness、`webgis_diagram_symbol_*`→map_design、`webgis_*_paper_scale_*`→cartography_paper_scale_*）。与 #2298 披露一致，当前 HEAD 仍在。涉及能力为 03/04 线及 scenario 线产品，非本线所有权。**文档化降级 `GIS_MANIFEST_STRICT=0`** 仅用于需要 app 启动的旅程测试；不作为生产通过证明。
4. debt ratchet：check 通过（exit 0；报告内 x 标记为既有 slack 内条目）。
5. 前端 typecheck + scoped vitest：见 TESTS.md（回填）。

## 资源纪律

- 编译/测试并行 ≤4（MAKEFLAGS=-j4 上限，默认 -j2）；pytest 默认单进程或 `-n 2`；前端 vitest 1–2 workers；Playwright 1 worker；OMP/OPENBLAS/MKL=1。
- 同机约 15 个兄弟 worktree 活跃（01–04 线 + 历史线）；共享资源池，独立端口/临时目录/venv。

## token 计量

本机不可读 token 计量 → 如实记录 unknown。实际探索期 subagent 用量（可读）：A1 后端 ≈6.6M、A2 前端 ≈2.3M tokens（估算器输出，非平台计量）。
