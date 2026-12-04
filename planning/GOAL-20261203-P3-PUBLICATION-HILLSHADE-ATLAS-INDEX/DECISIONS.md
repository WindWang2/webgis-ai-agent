# DECISIONS — GOAL-20261203-P3

依据 subagent A（冻结栅格窗口接入点审计）与 subagent B（atlas 页序与 QA 门审计）的只读报告，
与本人在 ca20baee6 的直接读码核对。

## WP1 出版链地形晕渲嵌入

### D1：复刻 G26 数值栅格嵌入管线，不建第二条合成路径
- 新增 `render_hillshade_publication_window(...)`（新文件
  `app/services/raster_authoring/publication_hillshade.py`）：窗口/CRS/coverage 数学与
  `publication_window._render_window` 同构；**Horn 晕渲在 DEM 原生网格上计算**
  （`hillshade_array(dem, cell_size=receipt.ground_sample_distance_m)`，与
  `raster_cartography_converter._render_hillshade_png` 同组合），再把灰度 shade 场重投影到
  EPSG:3857 目标网格（斜率保真优于「先重投影 DEM 再算坡度」；Web Mercator 网格不承载
  cell_size 语义）。 nodata/NaN → 透明像元。
- 新增 `freeze_hillshade_bindings(session_id, document, *, revision,
  on_unresolvable)`（`publication_bindings.py`；会话 store 按 session 键隔离，
  owner 校验在导出入口已过 —— 同 hydrate_ref_sources 先例，无 owner_token 参数）：对 `type=="hillshade"` 层，
  从 raster-dem 源 url 解析 `ref_id`（`/layers/data/{ref_id}/terrain-tiles/` 形态）→
  `session_data_manager` 取 terrain payload（`ref:terrain-*`）→ scoped 路径校验 → `os.stat`
  冻结身份；绑定 payload 在 `_binding_payload` 形状上加 `mode:"hillshade"` + `azimuth`/
  `altitude`/`cell_size`/`encoding`；尾部同款 revision 复检。解析在**父进程 async 面**完成
  （spawn 子进程内 session_data_manager 不可达，与 numeric_raster 同纪律）。

### D2：绑定并入 `raster_bindings`（键=层 id，`mode` 区分），零签名变更
- `compile_publication_page`/`render_publication_pdf`/worker options 已透传 dict；
  hillshade 绑定加 `mode:"hillshade"` 后：`_render_publication_pdf` 的
  `raster_layer_unavailable_vector_pdf` 判定按 `source_id` 匹配自动豁免；
  `_post_compile_omissions` 按 `embedded=True` 自动放行 blocking。

### D3：编译面插入点 = mapspec_to_svg hillshade 分支（:2243）
- 有绑定 → 参数化后的 `_embed_numeric_raster_window`（按 `binding["mode"]` 分派渲染函数；
  成功诊断码按 mode 分派：hillshade → `hillshade_embedded_frozen_window`，numeric →
  `raster_window_embedded`）。
- 无绑定 → 保持既有 `hillshade_not_vectorizable` + continue（**byte-stable**：不冻结
  hillshade 绑定的调用面——纯 vector-pdf 路由/前端孪生语料——行为零变化）。

### D4：语义矩阵（三码互斥，按层）
| 场景 | omission reason（mixed manifest） | diagnostic code |
|---|---|---|
| env 开 & DEM 可解析 & 窗口成功 | （不省略） | `hillshade_embedded_frozen_window`（info） |
| env 开 & DEM 缺席/不可解析 | `hillshade_dem_missing` | `hillshade_dem_missing`（warning） |
| DEM 在但窗口冻结失败（stat/CRS/gsd 缺失） | `hillshade_not_vectorizable` | `hillshade_not_vectorizable` |
| `PUBLICATION_HILLSHADE_EMBED=0` | `hillshade_not_vectorizable` | `hillshade_not_vectorizable`（今日行为逐字节） |
- blocking 语义不变：任何 omission（含 dem_missing）在 blocking 下 409
  EXPORT_BLOCKED_INCOMPLETE；allow_partial 下进 manifest 并继续导出其余层（测试③走 allow_partial）。
- env 读点唯一：`mixed_map_export` 冻结入口（编译器行为由「绑定在场与否」隐式承载）。

### D5：词表登记（服务端专有码先例 = `raster_window_*`）
- `RENDER_DIAGNOSTICS` + `EMITTER_REGISTRY` 新增两码；`hillshade_embedded_frozen_window`
  发射器 = `app.services.mapspec_to_svg`；`hillshade_dem_missing` 发射器 =
  `app.services.mixed_map_export`。**无前端孪生**（G26 raster_window_* 先例：注册表支持
  仅服务端码；前端 `hillshade_not_vectorizable` 既有断言不受影响）。
- `frame_products/verification.py`：OBSERVATION_MODES（观察模式分级）**不动**——诊断码不是
  观察模式，塞入会破坏 mode 分级与 summary 计数。改为新增闭合词表
  `HILLSHADE_DISCLOSURE_CODES = (embedded, dem_missing, not_vectorizable)`，观察回执可选
  `diagnostics` 键按此词表过滤后投影到帧行 `hillshade_disclosure`（additive，互斥测试锚点）。

### D6：取消检查点
- `mapspec_to_svg` 层循环顶部 + `publication_export` 逐页循环顶部加 `checkpoint()`
  （`app/lib/cancellation`，无 token 零开销）。PDF spawn 子进程内 token 不可达 → 子进程面
  既有 timeout+killpg 兜底，如实记录 ADR。

## WP2 图集成员索引页

### D7：插入点 = `publication_ir.plan_publication_pages`（结构性插入页，非第五驱动）
- `AtlasPolicy.include_index: bool = False`（additive，缺省 False=零行为变化，golden/字节稳）。
- **automatic 裁决**：设为 True 时对成员页 ≥3 的图集**自动**产出索引页（无需作者手工编排）；
  成员页 <3 → 不生成 + 披露。缺省 False 的理由：plan_publication_pages 输出被 IR golden
  链/同步链/atlas 既有测试三方锁定，缺省开将系统性轮换既有断言（与验收「既有回归不新增失败」
  硬 Oracle 冲突）。`POST /atlas/jobs` 经 `AtlasJobSpec.atlas` 自动携带该开关。
- 索引页 spec：`cover=False`、`page_id="index"`（保留字）、`bounds=成员页 bounds 并集`、
  `index_members=[{page_id,title,page_number,bounds}]`；`page_specs.insert(1, ...)`（首页之后、
  成员页之前）；成员页码 `page_number = idx+1` 自然 +1，`pages.py page_numbering` 零改动一致。

### D8：MAX_ATLAS_PAGES 口径 = 只数成员/内容页（索引页沿封面豁免先例）
- 常量不动；`manifest._MAX_PAGES` 21→22；`jobs/views.py` 页帽 [:21]→[:22]；
  `pages.sync_pages` 预算判断按 `structural` 行豁免。ADR-0322 写明口径与理由
  （索引页计入口径会把 21 帽连锁触雷：pages.py:72 硬拦截/manifest 截行）。

### D9：索引页渲染 = `_render_toc_svg` 姐妹 + `render_inset_locator`
- 新增 `_render_index_svg(ir, index_page)`（publication_export.py，置于 `_render_toc_svg` 旁）；
  每成员调 `svg_marginalia.render_inset_locator`（既有先例，返回独立 SVG 片段）+ 页码/页题
  `<text>`。不走 C2 组件 IR（组件 ≤32 帽；封面同款豁免）。
- `compile_publication_page` cover 分支旁加 index 分支；atlas_batch `page_compiler.inject_page_header`
  对 index 页跳过（自带页码表）。

### D10：QA 第 5 门 `verify_index_page(report, bindings, *, min_members=3, index_requested)`
- 成员 ≥3 且请求索引：索引页必须存在且页码集合==成员页页码集合，违者
  `atlas_index_page_missing`/`atlas_index_members_mismatch`；
- 成员 <3 且请求索引：`index_page_skipped_few_members=True` 披露（不 fail），出现索引页反而
  fail（`atlas_index_page_unexpected`）；
- 未请求索引：`index_page_present=None`（门不适用）。
- `AtlasQaReport` 加 `index_page_present: Optional[bool]=None`、`index_page_skipped_few_members:
  bool=False`；executor 在首个 QA 通过点后追加一次调用（失败上报路径零改动）。

### D11：generated_files 零改动
- 索引页是 PDF 内一页：随既有 `ref:export/*` 台账行 + producers.py `alias_of` 承载；
  manifest 的 pages 投影（`_atlas_page_entry`）自动透出索引页记录 → ADR-0314 适配器血缘
  （`FileProvenance.kind="atlas", authority_id=job_id`）自动指向图集批次。测试⑩验证该投影。

## WP3 文档
- **ADR-0322**（分配时为 0317；0316 已被 #2318 占用，顺延；目标书预案「顺延并记录」）。
- `CANCELLATION_COVERAGE.md` 跑 `scripts/gen_resource_certification.py` 再生（文件头明示勿手改）；
  若生成器文件清单不含 `mapspec_to_svg.py`/`mixed_map_export.py` 的计入口径，按生成器既有
  清单机制处理并在 LEDGER 记录实际输出。
- `UBIQUITOUS_LANGUAGE.md` 无出版/图集术语表（实测仅散点 scene.mode 条目）→ 条件不成立，不改。
