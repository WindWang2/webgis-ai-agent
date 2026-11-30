# ADR-0312: Cube 活窗口 — 视口驱动的多维栅格数据交付与跨时相定量探查

- status: Accepted
- date: 2026-11-30
- relates-to: ADR-0141（Lakehouse Cube Explorer UI）、ADR-0135（Lakehouse V8 Versioned Cubes）、ADR-0249（Spatial Data Lakehouse & Cube V6）、ADR-0299（Frame Product Contract）、ADR-0119（Labeled Cube V7）
- line: GOAL-20261129-05（分支 `zcode/goal-raster-cube-live-window-20261129-*`）

## Context

ADR-0141 已交付 cube explorer（JSON window 客户端 canvas 上图、懒加载
LRU/预取/丢帧的 timeline 播放器），但那是**一次性窗口**语义：用户手工填
索引切片/标签选择 → 全窗口数组回传 → 内存播放。缺口：

1. 窗口请求没有**地理视口**形态（bbox/CRS/像素/时相选择器/预算），
   pan/zoom 导航没有数据交付契约；
2. 读取没有 typed receipt（实际范围/网格/分辨率/mask/版本/触达块/字节/
   截断），UI 无法诚实披露"看到的是什么"；
3. cube 契约无 units、窗口读无缓存层、zarr 侧无 overview/声明式降采样；
4. 跨时相/变量定量比较缺服务（错位像元风险、除零语义、单位兼容）；
5. lakehouse cube 无 Pi 工具面（build/window 仅 REST 可达）；
6. 派生栅格（比较结果）没有注册为 MapSpec 表达层的通道。

同时 README「动态栅格图层」路线文字已被 0141 部分兑现，需要区分：
本 ADR 交付的是**可持续导航的活窗口数据交付 + 视图—分析一致性**，
不是替换播放器。

## Decision

### 1. Viewport 契约（`lakehouse/cube_window.py`）

`CubeViewportRequest = {session_id, ref, bbox[minx,miny,maxx,maxy],
bbox_crs, time_labels|time_index_range, variables, decimate{method,
out_size, assume_continuous}, max_cells, use_cache}`。

解析顺序：请求 bbox 归一化 → 反经线 typed 拒绝（`minx > maxx` 或
lon 越界 ±180）→ cube CRS 换算（**只动四至**，`rasterio.warp.
transform_bounds`）→ 像元范围（extent）索引窗口 → 既有读入口
（`read_session_cube_window` / `read_session_labeled_window`，
**零新读取原语**）→ typed receipt。

Extent 语义：bbox → 覆盖它的像元范围（`floor`/`ceil` 到像元边界），
请求窗口被返回像元**精确覆盖**；整数对齐 bbox 不超读。网格不可逆时
降级为中心点相交（回执 `bbox_match="center"` 披露）。

Receipt 携带：`request`（原样回显）/ `grid`（crs、bbox_cube_crs、
bbox_request_crs、bbox_match、窗口局部 transform、shape、source_shape、
resolution、decimated、times）/ `variables`（shape/dtype/nodata/units
声明态）/ `selection`（cells、cells_returned、touched_chunks、
total_chunks、chunk_bytes、approx_bytes）/ `warnings` / `cache`。

### 2. 有界与诚实拒绝

- 反经线：栅格栈无跨经线读原语 → typed 422
  （`CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED`）；
- 预算：`max_cells` 经既有 `plan_selection` 预检 + 读入口闸；JSON
  化经既有 `cube_json_response`（1M cells / 32MiB → 413）；
- 降采样是**显式声明**（`decimate`）：`nearest|mean`，整型 dtype 拒绝
  mean 除非显式 `assume_continuous`（分类语义红线 —— 绝不对类别码取
  均值）；回执永远带 `decimated/method/out_size/source_shape`；
- units 走 additivity：写入方经 `write_labeled_cube(extra_attrs=
  {"units_per_variable": ...})` 声明，读取方只透传
  `units_declared` + 值 —— 无声明 = 诚实 unknown，绝不臆造。

### 3. 缓存分层（数据/表达分离）

进程内**字节有界** LRU（默认 96MiB，env 可调）。缓存键 = 数据身份
（session scope + ref + bbox + crs + slices + variables + decimate +
max_cells）——**不含色阶/透明度等表达**（表达全在客户端）。ref 失效
经 `ref_lifecycle` 既有观察者协议清 `(session, ref)` 前缀；TTL/重启
由进程生命周期兜底（重启 = 缓存全失 = 重读，绝不僵尸）。

### 4. 跨时相定量比较（`lakehouse/cube_compare.py`）

- **比较永远发生在源分辨率**（回执 `comparison_scale="source-native
  pixels"`）—— 可视热力不冒充物理量；
- 对齐：同 cube 内 A/B 时相同网格（同一 transform）；跨 cube 仅接受
  labeled `require_aligned` 通过的对（V6 对无对齐入口 → typed 拒绝，
  提示先 revise/重建）—— 错位像元永不相减；
- nodata 联合掩膜（回退链：逐变量 `nodata_per_variable` → group attrs
  `nodata` → V6 合成投影 `nodata` —— V6 cube 的 nodata 写在每 band
  数组 attrs、group attrs 不携带，与 open/describe 同构回退，绝不让
  哨兵值当数据）+ 除零/无效基 NaN 掩膜（绝不补 0/补 1，回执披露
  `nan_pixels` 与 `missing_rate`）；
- 单位：未声明 → warning 诚实 unknown；`assume_compatible` 显式放行
  并永久披露；
- 锚点全时相序列（`cube_point_series`）：单 cell 读，缺步 null（不补
  值不插值），CRS 换算 typed；time 轴按变量自身 dims 定位
  （`(band,time,y,x)` 等不错位），无 time 轴变量 typed 拒绝，单请求
  ≤64 步（`MAX_SERIES_STEPS`）。

### 5. 冻结（`lakehouse/cube_freeze.py`）

单变量契约（G20 单波段连续表达 —— 多变目 typed 拒绝，不静默丢弃）；
commit 失败清理孤儿 GTiff。比较成果 → 有界 GTiff（窗口局部 transform、
float32、NaN→nodata 哨兵）
→ session `numeric_raster` ref → **G20 `commit_expression` 单事务**
（UpsertLayerIntent + numeric_raster source 同笔落库；CAS/幂等/stale
语义全部继承既有契约）。不新建导出/图例管线。`expected_revision=None`
时读当前 revision（route/工具面常见缺省）。

### 6. Pi 工具面（`app/tools/cube_window_tools.py`）

`webgis_cube_window_{describe,open,series,compare,freeze}`，全部
`result_size_policy=inline_small` + bounded summary + ref —— **数值
网格绝不入 LLM 上下文**。`open` 缺省读源分辨率，`decimate=true` 才
声明式降采样（能力与描述一致）；session 经 `_resolve_session_id`
（runtime context 已校验 id，LLM 提供的不一致即拒）。`ref:cube/…` 是 disk-cursor（artifact
registry 派生路径），args model 字段声明 `json_schema_extra=
{"ref_cursor": True}` 走既有声明式豁免通道（零 registry 核心改动）。
freeze 的 G20 错误归一 `CAS_SUPERSEDED` + correction_hint。

### 7. UI 活窗口（`frontend/lib/map-kit/cube-live-window.ts`）

数据湖新子页签「活窗口」（ADR-0141 的 append-only 注册：LAKEHOUSE_SUBTABS
+ 一个渲染分支，删除即下线）。引擎纪律：300ms 防抖尾态 + 单调 seq
过期丢弃（abort 只能取消传输，seq 保证"迟到的旧帧绝不覆盖新视图"）+
同键在途合并 + 字节有界 LRU + 时相滑动预取。视口跟随订阅既有
`ViewportContext`（§12 结算 + 指纹去重 + epoch stale）—— opt-in 显式
开关。色阶：自动域或锁定域（跨时相比较不变，显式标注）；nodata 恒
透明；点击读数客户端最近邻 + 显示分辨率诚实标注；上图走既有
HeatmapRasterSource 通道（No Raster Push 红线保持）。比较区：A/B 时相
+ difference/relative/ratio + 差值画布（difference 对称域）+ valid/
NaN/missing 统计 + 冻结按钮。序列图经 next/dynamic 按需加载
（recharts 不入常载 bundle），`connectNulls=false` 不补值。

## Consequences

- **零基础算子改动**：cube_store / cube_schema / geo_raster / raster_
  authoring / tile_service 零修改；读取全部经既有入口。
- **共享面接线**：`app/main.py` 2 行（import + include_router）、
  `app/tools/__init__.py` 1 行（注册入口 append）、`lakehouse-tab.tsx`
  2 处 append（子页签 + 渲染分支）、`messages/*/lakehouse.json` 新
  `live.*` 键（append-only）。
- **J1–J4 验收**：已知值 oracle（extent/decimate/compare/freeze/series
  逐值手算）、读取计数证据（窗口→触达块收缩）、真 Pi 旅程
  （PI_JOURNEY_E2E=1 opt-in，服务端核对 MapSpec 层 + 物化文件 + 数值
  oracle）、对抗矩阵（反经线/跨租户/猜 ref/预算/缺帧/分类 nodata/
  跨 cube 拒绝/重启恢复）。
- **未覆盖边界**：zarr cube 无金字塔（降采样在已读窗口上做，IO 有界
  性由 max_cells 把守）；跨 cube 比较只支持 labeled 对齐对；反经线
  不支持（typed 拒绝）；真浏览器 E2E 见 PR 正文状态。
