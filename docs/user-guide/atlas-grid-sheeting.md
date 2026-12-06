# 图集网格分幅（Map Series Grid Sheeting）用户指南

> 状态：与代码同步（2026-12-05）。决策依据见
> [ADR-0323](../adr/0323-atlas-grid-sheeting.md)（分幅算法）与
> [ADR-0327](../adr/0327-atlas-grid-workbench.md)（REST/UI 入口）；
> 跨格式整饰一致性见 [RENDER_EXPORT_PARITY](../cartography/RENDER_EXPORT_PARITY.md)。

## 网格分幅是什么

网格分幅把一个地理范围（WGS84 bbox）按**统一比例尺**切成规则的 rows×cols
图幅——每幅一页、同一页面尺寸、相邻图幅按固定重叠率搭接，产出单一矢量 PDF
图册。这是系列地图/地形图图幅的标准产品形态（区别于「一区一页」的 category
分页：category 页的范围是数据拟合的，不是格网的）。

每本网格图册包含：

- **封面/目录**（可选，`include_cover`）；
- **索引页**（请求 `include_index` 且成员 ≥3 时自动生成）：rows×cols 网格
  示意，每格一个图幅缩略 + 图幅号 + 页码；
- **图幅成员页**：每页地图按图幅 WGS84 范围裁剪，标题含图幅号（如「图幅 A-01」），
  左下角整饰块标注 `图幅 A-01 · 1:50000` 与四向邻接（`N:A-02 · S:B-01 ·
  E:— · W:—`）。

## 如何请求

入口有三（ADR-0327 起）：

1. **UI 工作台**（推荐，无需写参数）：地图工作台 → 制图排版 → 「网格分幅
   工作台」分区——填请求范围（或点「取当前视图」）、目标比例尺、页面尺寸、
   边距、重叠率，表单实时显示 rows×cols 图幅数预览（可叠加网格线到地图），
   提交后结果面板列出全部图幅（图幅号 / 页码 / 四向邻接）；逐页进度与
   PDF/manifest 产物在任务中心随完成进度可见。
2. **REST**：`POST /api/v1/atlas/jobs` 的 `atlas` 策略块带 `grid_sheeting`
   键（snake_case，形状同下表）；提交响应回显 `grid_summary`（rows / cols /
   sheet_count / projection / scale）。只读预览（不立项 job）：
   `POST /api/v1/atlas/jobs/preview-grid`，响应含逐幅 WGS84 边界与邻接。
3. **agent 工具** `export_atlas` 的可选参数 `grid_sheeting`（Python API 走
   `AtlasJobSpec.atlas.grid_sheeting`）：

```json
{
  "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
  "target_scale": 50000,
  "page_width_mm": 297,
  "page_height_mm": 210,
  "margin_mm": 10,
  "overlap_ratio": 0.05
}
```

| 字段 | 含义 | 约束 |
|---|---|---|
| `bbox_wgs84` | 请求范围 (W, S, E, N)，度 | W<E；\|lat\|≤85；经度跨度 <180° |
| `target_scale` | 目标比例尺分母（50000 = 1:5 万） | 100–10,000,000 |
| `page_width_mm` / `page_height_mm` | 单页纸张毫米尺寸 | >10–1200 |
| `margin_mm` | 印刷边距（单侧，mm） | 0–60；不得吞掉整页（可用幅面 >0） |
| `overlap_ratio` | 相邻图幅重叠率 | 0–0.2，缺省 0.05 |

行列数由参数确定性推导：单幅实地尺寸 = 可用幅面 × 比例尺；步距 = 幅 ×
(1−重叠率)；网格中心对齐请求范围中心。同一请求恒产出同一分幅计划（纯函数）。

## 投影规则

- 中心纬度 <60°：UTM 六度带（范围中心所在带；角点距中央经线 >3° 时 manifest
  披露 `grid_zone_edge_distortion`，失真仍 <0.2%）；
- 中心纬度 60–85°：Albers 等积（标准纬线按范围纬度跨度拟合）。

## 上限与拒绝

- 图幅数上限 = `min(page_budget, 20)`。网格页联合保证覆盖请求范围，**超限是
  typed 拒绝而非截断**（截断会留下覆盖缺口），错误码 `grid_too_many_sheets`
  附建议比例尺（把 `target_scale` 调大到该值即可装进预算）。
- 跨 180° 经线（`grid_crosses_antimeridian`）、极区 |lat|>85
  （`grid_polar_unsupported`）、经度跨度 ≥180°（`grid_extent_invalid`）等不可
  分幅范围在**规划期 typed 拒绝**——按入口时序：UI 工作台在填写阶段即给同码
  文案提示（不发请求）；REST 提交与预览端点 dry-run 即拒（job 不立项）；
  agent 工具路径本波无 dry-run，job 立项后在 worker 规划阶段 typed 失败
  （页预算/拒绝码同词表，无数据损伤）。拆分为两个范围分别分幅。
- 单幅 ≥ 请求范围时退化为 1×1 并在 manifest 披露 `grid_single_sheet`（非错误）。

## 与其他能力的边界

- **G34 作者计划**（`layout.print_layout`）与网格分幅互斥：作者计划拥有版面，
  网格请求拥有页面尺寸与图幅整饰——二者同时给出会被拒绝
  （`atlas_grid_conflicts_print_layout`）。
- **local 分级**与网格互斥：图幅页共享整幅分类、跨页绝对可比
  （`atlas_local_requires_grid_shared`）。
- 不做走廊分幅（strip map）、交互式分幅编辑与服务端栅格画幅（ADR-0323 边界）；
  UI 工作台的地图叠加是**只读预览线图层**（既有 `add_layer` 通道，提交前可
  关闭），不是交互式分幅编辑器（ADR-0327 D3）。
- 经 REST 提交暂不可请求索引页（`includeIndex` 未在白名单，本波只放行
  `grid_sheeting`，见 ADR-0327 边界）；agent 工具 / Python API 仍可请求。

## 质量门

网格模式图册交付前通过 6 门 QA（第 6 门为本能力新增
`sheet_grid_complete`）：① 图幅成员页数 = rows×cols；② 图幅并集覆盖请求范围；
③ 每页邻接标注与分幅输出逐页一致。结果进 manifest（`atlas.grid_sheeting` 块与
`qa.sheet_grid_complete`），失败 job 带逐项证据。
