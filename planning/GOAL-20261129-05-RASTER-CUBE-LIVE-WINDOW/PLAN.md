# PLAN — GOAL-20261129-05

## 北极星

**以真实数据版本、地理窗口、解析精度为权威的多维栅格活图层**：随 pan/zoom、变量/时相切换进行有界窗口/分块读取，量值/时间/nodata/色阶语义保留，用户可定量比较一个实际区域或像元，并冻结成可复现专题图。区别于既有一次性 window canvas 与整帧播放器：**可持续导航的多维栅格数据交付 + 视图—分析一致性**。

## 纵向切片（每片可运行、可测、可提交）

### VS1｜WP1+WP2 后端：viewport 契约 + 有界窗口交付（预算 45M）
- `cube_window.py`：`CubeViewportRequest{session_id, ref, bbox_wsen, bbox_crs(默认4326), out_size(≤2048), time(标签/索引选择器), variables(显式列表或全部-声明), resample_policy(enum: source_exact | decimate(声明式 nearest/bilinear/average), categorical 强制 nearest), max_cells}`；解析 cube descriptor（dims/coords/crs/transform/nodata(+per-var)/units(extra_attrs 声明才有效)/schema version/ref revision）。
- bbox→索引窗口换算：坐标 CR→cube CRS（rasterio.warp.transform_bounds，仅对 bbox 四至，**不重采样数据**）；反经线：bbox 跨 ±180 时 typed 拒绝（`ANTIMERIDIAN_UNSUPPORTED`，诚实拒绝而非错误结果）；窗口钳制 + max_cells 预算 + chunk 触达证据（复用 chunk_planner）。
- `CubeWindowReceipt`：`{actual_bbox(cube CRS + 请求 CRS), grid{shape, transform, resolution, decimated: bool, method}, variables{n: {shape, nodata, units_declared, units?}}, selection{cells, touched_chunks, total_chunks, approx_bytes}, version{ref, revision, cube_schema_version, input_fingerprint?}, truncations[], warnings[], cache{hit, key}}`。
- 进程内字节有界 LRU 缓存：key = (tenant_scope(session), ref, cube fingerprint, bbox, crs, out_size, time, variables, resample)——**不含样式**（数据/表达分层）；ref 失效钩子清缓存。
- REST：`POST /api/v1/cube-window/open`（新 routes 文件 + main.py 一行）。
- 测试：合同/预算/CRS 换算/反经线拒绝/变量与 nodata/缓存命中与失效/权限（跨 session 404）/时相选择器/单元 oracle（合成 4×4 已知值 J1 前半）。
- 验收：`pytest tests/unit/lakehouse_cube_window -q` 全绿；ruff 无新增。

### VS2｜WP2 前端：活窗口客户端 + 面板（预算 40M）
- `frontend/lib/api/cube-window.ts` typed client；`frontend/lib/raster-authoring/cube-window.ts`：viewport 订阅（moveend 防抖 250ms 可调）、AbortController、单调 seq 过期丢弃、同 key in-flight 合并、滑动时相预取（复用 createTimelineLoader 语义）、字节有界 LRU（如 96MB 可配）。
- `cube-live-layer.ts`：变量/时相/色阶状态机；`domain` 锁定（共享 domain 供 A/B）；nodata/units 显示。
- `live-window-panel.tsx` 挂数据湖「查询」子页签新分区：选 cube→开活窗口→跟随视口 toggle；cell click 值读出（客户端最近邻 + 标注显示分辨率 vs 源分辨率）；时间游标同步；键盘可达/双语/reduced-motion。
- 测试：单测（防抖/丢弃/合并/LRU 驱逐/域锁）+ 组件测试（fixtures 模式）。
- 验收：vitest 全绿 + typecheck + lint。

### VS3｜WP3 跨时相/变量定量比较（预算 40M）
- `cube_compare.py`：同 ref 或 require_aligned 的双 ref；A/B 时相（或变量对）在相同地理锚（点/bbox ROI）；差值/相对变化（除零→typed mask，nodata 联合掩膜）；单位声明不一致→typed 拒绝（显式 assume_compatible 才放行+披露）；有效像元数/缺失率/时间范围/单位/版本回执；显示域 vs 源精度声明（比较在源分辨率，显示可降采样）。
- 点/ROI 时序：锚点全时相 cell 读（一次读 (t,y,x) 切片），ROI 逐时相有效均值+计数；缺时相 gap 不补值。
- REST：`POST /cube-window/compare`、`POST /cube-window/series`；Pi 有界 summary。
- UI：A/B 对比视图（锁共享色阶显式标注/独立色阶）、序列曲线（recharts）、光标-时相联动。
- 测试：手算 oracle（已知值立方）、单位不兼容、对齐拒绝、nodata 传播、gap 时相。

### VS4｜WP4 冻结与专题图（预算 30M）
- `cube_freeze.py`：比较/窗口成果→有界 GTiff（session raster store，≤源分辨率×窗口）→注册 numeric_raster ref→UpsertLayer(raster_style 表达+legend_spec) 单事务 MapSpec 突变（消费 raster_authoring.commit_expression 的既有管线或等价直用 apply_gis_mutation）；frozen 层带 data_revision；源失效→STALE_BINDING typed。
- 快照导出：消费 raster_authoring export_snapshot（PNG+legend sidecar，同 LUT）；帧产品（ADR-0299）消费既有接口，不新建导出通道；导出侧声明渲染分辨率 vs 源分辨率、掩膜、统计尺度。
- 重开项目/刷新版本：frozen ref 仍指向合法 snapshot，否则 typed stale。
- 测试：冻结→导出→读回一致性；重复 freeze 幂等（mutation_id）；撤销/过期→typed。

### VS5｜WP5 Pi 双入口 + 真实旅程（预算 30M）
- `app/tools/cube_window_tools.py`：`webgis_cube_window_describe/open/slice/series/compare/freeze`（名称在既有 raster tool family 词表内扩展，schema 严格、bounded summary+ref、native/deferred 资格走既有 pi_tool_spec 预算）；注册入口 `app/tools/__init__.py` append 一行。
- Pi 真运行时旅程（vendor rpc-entry + 扩展 + registry + 后端 + stub LLM）：「看某 cube 去年 7–9 月 NDVI→开活窗口→点击比较两期→锁色阶→冻结导出」；普通 UI 同服务复现。
- 测试：工具 schema/预算/拒绝路径 + 真 Pi 旅程脚本（stub 模型，记录为 stub）。

### VS6｜WP6 验收 J1–J4 + 基准 + 文档（预算 25M）
- J1 合成 4×4/8×8 已知值（含 nodata/单位/transform）全链 oracle——与 VS1–VS3 单测协同，汇总成验收矩阵。
- J2 中等规模 COG/Zarr fixture（多时相有 chunk）：pan/zoom 竞态（慢响应+新视口）、缓存计数、取消、权限、读取块计数证据、真图层不闪回旧日期。
- J3 真 Pi+backend+browser 全旅程（Playwright real mode，stub 模型）：选 cube→活图层→两期对比→像元/ROI 曲线→锁色阶→冻结→导出→验证图例/时段/mask/单位；普通 UI 复现。
- J4 对抗：非同网格、反经线、DST/缺帧、不兼容单位、分类 nodata、跨租户、猜 ref、过期源、重复 freeze、重启恢复。
- 基准：3–4 种窗口/数据规模，旧全窗口 fetch vs 新 viewport 路径（同机同数据同配置），报样本量/中位数/必要 p95/峰值 RSS/实际读块数与 bytes。
- ADR-0311 + README/文档 + 漂移门禁（如有生成物）。

### Review 与门禁（预算 15M）
- C 独立 review R1→fix→R2→fix→R3（P0–P2 全关）；最终：ci-local --fast + 本线 pytest 全量 + 前端 vitest/typecheck/lint/build + Playwright 本线 journey + `git diff --check` + PR。

## WP→验收映射

| WP | 验收 |
|---|---|
| WP1 | receipt 契约单测 + schema 漂移门禁 + J1 |
| WP2 | 读取块数/bytes 证据 + LRU 界 + 竞态测试 + 基准 |
| WP3 | 手算 oracle + 单位/对齐拒绝 + 序列 gap |
| WP4 | 冻结→导出一致性 + stale typed + 幂等 |
| WP5 | Pi 真运行时旅程 + 工具预算 + UI 同服务 |
| WP6 | J1–J4 + 基准 + ADR |

依赖：VS1 先行（契约是所有下游的根）；VS2/VS3 可并行开发但都依赖 VS1 receipt；VS4 依赖 VS3；VS5 依赖 VS1–VS4；VS6 贯穿。
