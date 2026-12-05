# PLAN — GOAL-20261204-P2 图集网格分幅

## 数据流（网格模式）

```
AtlasJobSpec.atlas.grid_sheeting (dict, 与 include_index 同级)
  → planner.plan_atlas_binding
      → grid_sheeting.plan_grid_sheets(GridSheetingRequest.model_validate(dict))   # typed 拒绝
      → plan_publication_pages(document, atlas=spec.atlas, grid_sheets=[...])      # 成员页=图幅
  → executor：compile_atlas_page(grid_sheet=binding.grid_sheet, grid_index=...)     # 整饰叠加
  → qa.verify_sheet_grid（第 6 门 sheet_grid_complete）
  → manifest：atlas.grid 块 + qa.sheet_grid_complete 披露
```

## WP1 `app/services/atlas_batch/grid_sheeting.py`（新文件）

- `GridSheetingRequest`：`bbox_wgs84`(W,S,E,N 有界)、`target_scale`(100..10^7)、`page_width_mm/page_height_mm`(10..1200)、`margin_mm`(0..60)、`overlap_ratio`(0..0.2, 缺省 0.05)。
- `GridSheet`：`sheet_id`("A-01" 行字母+两位列号，西北起行优先)、`row/col`、`projected_bounds`、`bounds_wgs84`、`scale`、`neighbors{n,s,e,w}`。
- `GridSheetingPlan`：`projection`、`rows/cols`、`sheets`、`coverage_ok`、`disclosures`、`request`。
- `plan_grid_sheets(request)`：投影选择（|中心纬|<60 → UTM 带 EPSG:326xx/327xx；否则 aea）→ 投影 extent → 单幅实地尺寸=(可用页宽/1000)×比例尺 → 步距=sheet×(1-overlap)、行/列数=ceil 张数、网格中心对齐 extent 中心 → 4 角+4 边中点反投影 → WGS84 bbox → 邻接 → coverage。
- 拒绝/披露（MapSpecSchemaError typed，不抛裸异常）：`grid_crosses_antimeridian`（W≥E）、`grid_polar_unsupported`（|lat|>85 或 S≥N 视为极区/非法区间——S≥N 另有 `grid_extent_invalid`）、`grid_too_many_sheets`（>MAX_ATLAS_PAGES，附建议比例尺）、披露 `grid_single_sheet`（rows==cols==1 退化）。
- 确定性：纯函数、无时钟/随机；Transformer 按 (proj4 字符串) `functools.lru_cache`（确定性缓存，非全局可变态）；数值 round（投影 3 位、WGS84 9 位）。

## WP2 计划/编译/索引/manifest

- `publication_ir.AtlasPolicy.grid_sheeting: Optional[Dict[str, Any]] = None`（与 include_index 同级；缺省 None = 旧计划零变化）。
- `plan_publication_pages(..., grid_sheets: Optional[List[Dict]] = None)`：grid 请求在场但 sheets 缺席 → `grid_sheeting_requires_plan` typed 拒绝；sheets 在场 → 成员 page_specs = 图幅（page_id=sheet_id、title 含图幅 id、bounds=WGS84 bbox、frame_index=None、无 filter → 整文档视口裁剪），跳过 driver 分支；封面/索引插入/去重/编号/G34 覆写/component_ir 全部复用既有机制。
- `planner.plan_atlas_binding`：grid 请求 → 先 `plan_grid_sheets` 再传入；`AtlasPlan.grid: Optional[GridSheetingPlan]`；网格成员 binding 增 `grid_sheet` dict（进指纹投影，仅网格页有该键）。
- `page_compiler.compile_atlas_page` 增 kwargs `grid_sheet`/`grid_index`：
  - 内容页：右下角最小整饰块（图幅 id · 1:scale · N/S/E/W 邻接 id），XML 转义、只用页纸像素、不改 viewBox；
  - 索引页：网格模式自绘 rows×cols 示意（每格 `render_inset_locator` 缩略 + 图幅 id + 页码），替换 `_render_index_svg` 产物（publication_export.py 不改；预算闸复刻 `min(svg_budget_remaining, _MAX_PAGE_SVG_BYTES)`）。
- `manifest.py`：`_MAX_PAGES` 口径注释改「成员页（网格模式=图幅数）≤ MAX_ATLAS_PAGES」；manifest `atlas` 增 `grid` 披露块（rows/cols/scale/projection/coverage）。
- `app/tools/atlas_export_tools.py`：`export_atlas` 增可选 `grid_sheeting` 参数（dict 透传 atlas_policy；app/tools/** 不在禁区）。

## WP3 QA 第 6 门与测试

- `qa.py`：`AtlasQaReport.sheet_grid_complete: Optional[bool] = None`；`verify_sheet_grid(report, bindings, *, grid_plan)`（未请求网格 → None，executor 不调用）：① 网格成员页数 == rows×cols；② 图幅并集覆盖（投影 min/max ⊇ 请求 extent 且 WGS84 min/max ⊇ 请求 bbox）；③ 每页 `binding.grid_sheet` 与 plan 图幅 sheet_id/neighbors 逐页一致（page_compiler 注入源即 binding，QA 锁同一事实源）。违规码：`grid_sheet_count_mismatch` / `grid_coverage_insufficient` / `grid_annotation_mismatch`。
- executor 在 `verify_index_page` 后调用 `verify_sheet_grid`。
- 测试：`tests/cartography/atlas_batch/test_grid_sheeting.py`（纯函数 ≥6：行列数、重叠、邻接闭合、并集覆盖、两个拒绝码、确定性逐字节）+ `test_grid_atlas_batch.py`（批次级 ≥4：3×2 → 6 成员页+索引页过 6 门、邻接逐页一致、超限拒绝 `grid_too_many_sheets`、`grid_sheeting=None` 零变化）+ 血缘 ≥1（索引页进 generated_files atlas 适配器证据）。端到端合成数据；WeasyPrint 缺席沿既有 skip 纪律。

## WP4 文档

- `docs/adr/0323-atlas-grid-sheeting.md`（Status: 已实现）：决策/边界/披露码表。
- `docs/cartography/RENDER_EXPORT_PARITY.md`：网格模式页级整饰项。
- `docs/user-guide/atlas-grid-sheeting.md`：新增图集网格分幅指南（现有图集无 user-guide 页，故新建）。

## 验证矩阵

1. `pytest tests/cartography/atlas_batch --no-cov -q`（≥12 新用例，全绿）；
2. 新增子集连续两遍；
3. `ruff check app/ tests/ main.py manage.py`；
4. `pytest tests/cartography -q` 既有回归无新增失败（按文件分批，并行度 ≤2）；
5. 3×2 网格端到端导出产物（executor 直跑，合成 12 区数据）；
6. `git diff --check`、禁区文件清单核对。

## 迭代预算

≤15 轮；每轮单一改动→亲自验证→LEDGER 记账。卡壳升级：3–4 轮换假设、5–7 轮换层级、8+ 轮质疑前提。
