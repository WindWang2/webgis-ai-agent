# ADR-0322：出版链地形晕渲嵌入（冻结栅格窗口）与图集成员索引页

日期：2026-12-04 · 状态：已实现 · 关联：GOAL-20261203-P3、ADR-0299（frame product 契约）、
ADR-0320/0314（生成文件交付）、ADR-0155（hillshade/raster-dem 表达力）、G26（混合导出）、
C14（PublicationIR）、ADR-0199（场景协议 / terrarium 数据面）

> 编号注记：目标书原定 ADR-0316 已被 `0316-spatial-prediction-workbench.md`
>（#2318）占用，按预案顺延至 0317（分配时为 0317，2026-12-04 实测空闲）；
> 同日 0317 撞号裁决改号为 **0322**（#2351 orchestrator 引用数占优保留原号，
> 见 `docs/adr/RENUMBERING_MAP.md`「2026-12-04 增补」）。

## 背景与问题

2026-12-03 基线（master `bf00e4a10`，本实现落于 `ca20baee6`）有两处出版链能力断层：

1. **地形晕渲**：live 地图经 MapLibre 原生 hillshade 层渲染（raster-dem 源，
   terrarium 瓦片），但出版链——`mixed_map_export`（G26 混合导出）对 hillshade 层
   无条件拒绝（`hillshade_not_vectorizable`，blocking 下 409），`mapspec_to_svg`
   编译面对 hillshade 层 `continue` + 披露，矢量 PDF（`publication_export`）省略
   栅格层（`raster_layer_unavailable_vector_pdf`）。分析侧已有 Horn 法预渲染能力
   （`raster_cartography_converter._render_hillshade_png` →
   `hillshade_array`），DEM 数据面在会话内已存在（terrain 摄入 →
   `ref:terrain-*` payload → `render_terrarium_tile` XYZ 服务）—— 出版件却拿不到
   同一份地形表达。
2. **图集索引页**：`atlas_batch` 对多页图集（成员页 ≥3）没有成员导航面 —— 用户
   拿到 7 页 PDF 却没有「每页是什么区、第几页」的索引；目录（TOC）只存在于
   封面文本页且无范围框/页码对位。

## Decision

### D1 晕渲嵌入 = 复刻 G26 数值栅格管线，不建第二条合成路径

- **冻结绑定**：新增 `freeze_hillshade_bindings`（`raster_authoring/
  publication_bindings.py`）：hillshade 层 → raster-dem 源 url 内嵌的会话
  terrain ref（`ref:terrain-*`）→ payload `file_path` + receipt（`bbox_epsg4326`
  = source_bounds、`ground_sample_distance_m` = cell_size，**冻结期固化，导出期
  不重估**）。同款纪律：scoped stat 身份（mtime_ns,size）、尾部 revision 复检
  （CAS_SUPERSEDED）、unbound 不静默。绑定并入 `raster_bindings`（键=层 id，
  `mode:"hillshade"` 区分）—— `compile_publication_page` /
  `render_publication_pdf` / worker options **零签名变更**；owner 校验在导出入口
  已过（会话 store 按 session 键隔离，同 `hydrate_ref_sources` 先例）。
- **窗口渲染**：新增 `render_hillshade_publication_window`（`raster_authoring/
  publication_hillshade.py`）：窗口/CRS/coverage 数学与
  `publication_window._render_window` 同构；**Horn 晕渲在 DEM 原生网格上计算**
  （cell_size = receipt 米制 GSD，随解码降采样同步放大），**灰度 shade 场再重投影**
  到 EPSG:3857 目标网格 —— 斜率保真优于「先重投影 DEM 再算坡度」（Web Mercator
  网格不承载米制 cell_size 语义）。nodata/NaN → 透明，绝不编码为 0 灰度。
- **编译面**：`mapspec_to_svg` hillshade 分支三态——绑定（mode=hillshade）→
  参数化的 `_embed_numeric_raster_window`（地理对齐 `<image data-g26-raster>`，
  z 序 = MapSpec 层序）；哨兵绑定（mode=hillshade-unavailable，冻结面注入）→
  精确披露码；无绑定 → 既有 `hillshade_not_vectorizable`（**字节不变**：纯
  vector-pdf 路由 / 前端孪生语料零影响）。PDF 面**零改动**：既有
  `_layered_page_html` 把 `<image>` 切成 HTML `<img>` 层叠 → WeasyPrint 真实
  图像 XObject（G26 E0.2 已证链路）。
- **诊断词表（三码互斥，按层）**：

  | 场景 | omission reason（mixed manifest） | diagnostic |
  |---|---|---|
  | env 开 & DEM 可解析 & 窗口成功 | （不省略） | `hillshade_embedded_frozen_window`（info） |
  | env 开 & DEM 缺席/不可解析 | `hillshade_dem_missing` | `hillshade_dem_missing`（warning，经哨兵由编译面发射） |
  | DEM 在但窗口冻结/渲染失败 | `hillshade_not_vectorizable` | `hillshade_not_vectorizable` |
  | `PUBLICATION_HILLSHADE_EMBED=0` | `hillshade_not_vectorizable` | 同上（回归今日字节行为） |

  两码登记 `RENDER_DIAGNOSTICS` + `EMITTER_REGISTRY`（服务端专有码，同
  `raster_window_*` 先例：冻结绑定/DEM 解析只存在于服务端导出面，前端孪生无
  对应发射点）。`frame_products/verification.py` 新增闭合词表
  `HILLSHADE_DISCLOSURE_CODES`（观察回执 `diagnostics` 键的可采信子集，投影到
  帧行 `hillshade_disclosure`）——诊断码**不是观察模式**，不进
  `OBSERVATION_MODES`（模式分级与 summary 计数语义不被污染）。
- **回退开关**：`PUBLICATION_HILLSHADE_EMBED=0`（假值词表 0/false/no/off，
  调用时读取，读点唯一在 mixed 冻结入口）→ 不冻结 hillshade 绑定，全部走既有
  诚实省略路径，字节回归基线。
- **typed 错误码**：`RASTER_ERROR_CODES` 增补
  `TERRAIN_REQUIRES_SINGLE_BAND` / `TERRAIN_REQUIRES_CRS` /
  `HILLSHADE_CELL_SIZE_REQUIRED`（与 `render_terrarium_tile` 的 TerrainTileError
  词表同码 —— 晕渲拒绝渲染伪地形，证据完整性纪律）。

### D2 图集成员索引页 = 结构性插入页，非第五分页驱动

- `AtlasPolicy.include_index: bool = False`（additive；缺省 False = 既有图集
  IR golden / 页码面**字节稳**）。置 True 时对成员页 ≥3 的图集**自动**产出索引页
  （无需作者手工编排；`POST /atlas/jobs` 经 `AtlasJobSpec.atlas` 自动携带）。
- 插入位置 = 封面之后、成员页之前（`page_specs.insert(1)`）；页码 = 最终启用页序
  （成员页整体 +1），与 `print_layout_authoring.page_numbering` 同口径 —— 索引行
  随 `sync_pages` 进作者计划（`PrintPage.structural` 契约字段，`extra=forbid`
  schema additive），`page_numbering` 零改动即一致（测试⑦锁定）。
- 页面内容 = `_render_index_svg`（`_render_toc_svg` 姐妹，确定性文本页）：每成员
  `render_inset_locator` 简化矢量框（成员 extent 在图集总 extent 并集内的投影
  矩形）+ 页码/页题。缩略图生产者现状：全仓无「出版物页面小图」生产函数
  （`make_thumbnail` 输入须位图），故按目标书预案采用简化矢量框。不走 C2 组件
  IR（组件 ≤32 帽；封面同款豁免）；封面 TOC 条目过滤索引页（目录列成员，
  不列导航页）。
- **QA 第 5 门 `verify_index_page`**：请求索引页且成员页 ≥3 → 索引页必须存在且
  页码集合 == 成员页页码集合（`atlas_index_page_missing` /
  `atlas_index_members_mismatch`）；成员页 <3 → 不生成 + 如实披露
  `index_page_skipped_few_members`（出现索引页反而违规
  `atlas_index_page_unexpected`）；未请求 → 门不适用。索引页是导航结构页：
  门 3（分类一致性）/门 4（范围在场）豁免（与封面同口径）。
- **MAX_ATLAS_PAGES 计数口径 = 只数成员/内容页**（索引页与封面同为结构页豁免）。
  理由：索引页计入会连锁触雷——`sync_pages` 预算硬拦截、manifest/views 页帽截行、
  `PrintAtlasPlan.pages` schema 帽拒绝。各消费点同步：`manifest._MAX_PAGES`
  21→22、`jobs/views.py` [:21]→[:22]、`PrintAtlasPlan.pages` max_length 20→22、
  `sync_pages`/`operations` 预算按非结构行计数。常量 `MAX_ATLAS_PAGES` 本身不动。
- **generated_files 零改动（ADR-0314 适配器面）**：索引页是 PDF 内一页——随
  既有 `ref:export/*` 台账行 + `alias_of` 承载；executor result 的 `pages`
  投影（finish_job 原样持久化为 result_summary）经 producers.py
  `acceptance.pages` 只读投影自动透出索引页记录，血缘
  `FileProvenance(kind="atlas", authority_id=job_id)` 指向图集批次（测试⑩锁定）。

### D3 取消检查点

`export_mixed_map` 冻结完成后入口检查点（重渲染启动前）；`mapspec_to_svg` 层循环
顶部、`publication_export` 页循环顶部各加 `checkpoint()`（无 token 零开销）。
两条诚实边界：① 编译面函数级 catch-all 会把一切异常转降级桩 ——
`OperationCancelled` 显式穿出（取消回执不得伪装成「成功降级图」）；② PDF 面渲染
发生在 spawn 子进程，ContextVar token 不可跨进程 —— 进程面由既有
timeout + `killpg` 兜底（CANCELLATION_COVERAGE 表随生成器更新：
`mapspec_to_svg` 0/90→1/93，`mixed_map_export` 新行 1/28）。

## 边界（本 ADR 明确不做）

- 走廊分幅 / strip map、网格分幅、独立「索引图」产品面（G34 pages.py 红线不变）。
- 服务端 headless MapLibre（live 端原生渲染语义不在出版链复刻）。
- 栅格多画幅交互、frame 级标注覆写（ADR-0299 其余后续项）。
- 晕渲只来自 DEM（`ref:terrain-*`）；不做插值曲面（#2318 面不越界）。
- 前端孪生不改：`hillshade_not_vectorizable` 前端发射保持（live 编译面无绑定
  概念）；新码为服务端专有。
- MapSpec schema 零改动（raster-dem/hillshade 字段 v1.x 已足够；`extra="allow"`
  容纳源级 bounds 证据）。

## Consequences

- 含 hillshade 的 MapSpec 经 mixed 导出（png/svg/pdf）获得与 live 同源的地形
  表达；DEM 缺席/不可解析时诚实省略（blocking typed 409 / allow_partial 显式
  清单），绝不静默、绝不虚构。
- `include_index` 图集获得成员导航页；缺省图集字节不变。
- 回退：`PUBLICATION_HILLSHADE_EMBED=0` 单开关回到基线行为；`include_index=False`
  （缺省）回到基线行为。
- 已知近似（有界披露）：晕渲窗口解码降采样时 cell_size 随之放大（坡度在**实际
  被晕渲的网格**上成立）；显著 x/y 各向异性时 `anisotropic_cell_size` note
  披露；Horn 差分边界一圈输出 NaN → 成品窗口边缘存在 1px 透明环（fail-closed
  语义：无有效坡度不伪造灰度）；渲染器 notes（`horn_native_grid` 等）进
  placement 回执。解码网格受 `max_side`（2048）与 decode 预算双重钳制，
  Horn 中间数组峰值有界。
- 作者计划 JSON 形状：`atlas.pages[*]` 恒携带 `structural` 键（`extra=forbid`
  schema 契约字段，缺省 False）—— include_index=False 的旧计划亦然（additive
  形状变化，round-trip 兼容；golden/G34 契约测试锁定不破）。
