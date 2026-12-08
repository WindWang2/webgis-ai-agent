# ADR-0323：图集网格分幅（map series grid sheeting）+ 邻接图幅标注 + QA 第 6 门

日期：2026-12-04 · 状态：已实现 · 关联：GOAL-20261204-P2、
`docs/adr/0322-publication-hillshade-embed-and-atlas-index-page.md`（索引页与
`MAX_ATLAS_PAGES` 成员页口径）、ADR-0299（frame product 契约；本决策不改其
分页语义）、G34（print_layout 作者计划；互斥见 D6）、C14（PublicationIR 单一真相）

> 编号注记：0320–0322 预留给 P1 重编号波次（2026-12-04 实测空闲，现最高 0319）。
> 引用 P3 索引页 ADR 时一律写文件路径（0317 曾撞号，编号引用不可解析）。

## 背景与问题

2026-12-04 基线（master `d73b0d47d`）的图集批次（`atlas_batch`）分页来源是
`publication_ir.plan_publication_pages` 的五驱动（frames/category/feature/
time/product）——每一页的语义都是「数据子集」（一区一页 / 一块要素一页 / 一帧一页）。
**按地理格网把一个范围切成规则图幅**（系列图幅 / map series sheeting，每幅统一
比例尺、统一页面、四向邻接）没有表达面：

1. 制图学上标准的「图集分幅」产品（如国家基本比例尺地形图图幅）无法从既有
   driver 组合出来——category 页的 bbox 是数据拟合的，不是格网的；
2. `print_layout_authoring/pages.py` 明示 G34 **不新增**网格分幅算法（分页语义
   红线），分幅必须落在 atlas 层；
3. 图幅产品的核心整饰——图幅编号（A-01）、比例尺、四向邻接图幅号——无注入点。

## Decision

### D1 分幅几何 = `atlas_batch.grid_sheeting` 纯函数，成员页装配复用 PublicationIR

新增 `app/services/atlas_batch/grid_sheeting.py`：
`plan_grid_sheets(request, *, max_sheets=MAX_ATLAS_PAGES) -> GridSheetingPlan`。
**只产出图幅几何**（id / 投影范围 / WGS84 范围 / 比例尺 / 四向邻接 / 覆盖校验）；
成员页装配、去重、编号、索引页插入、G34 纸张覆写、component_ir 全部沿用
`plan_publication_pages`——新增加性参数 `grid_sheets`（sheets 在场时成员页 =
图幅；缺席 + 请求在场 = `grid_sheeting_requires_plan` typed 拒绝，禁止绕过分幅
规划静默拿到 driver 页）。`pages.py` 分页语义**零改动**（红线遵守）。

### D2 请求块承载：`AtlasPolicy.grid_sheeting: Optional[Dict[str, Any]]`

与 `include_index` 同级（加性；缺省 None = 旧 spec `extra="forbid"` 校验、
`job_params` 幂等投影零语义变化——仅多一个恒 None 键，部署瞬间旧 job 行不复用，
属一次性幂等键平移）。dict 而非 typed 模型：避免 lib（publication_ir）→ services
（grid_sheeting）反向依赖；闭合词表校验在**规划期**由 `GridSheetingRequest.model_validate`
执行（未知键/越界 → `grid_sheeting_invalid` typed 400 同词表）。

### D3 投影选择与分幅数学（确定性）

| 中心纬度 | 投影 | 参数 |
|---|---|---|
| \|lat\| < 60 | UTM 带 | zone=clamp(int((lon₀+180)/6)+1, 1, 60)；角点距中央经线 >3° 披露 `grid_zone_edge_distortion` |
| 60 ≤ \|lat\| ≤ 85 | Albers 等积 | `lat_0=φ₀ lon_0=λ₀ lat_1=S+span/6 lat_2=N−span/6`（标准纬线按 bbox 六分拟合） |

单幅实地尺寸 = 可用幅面（页面 − 2×边距，mm→m）× 比例尺分母；步距 = 幅 ×
(1−重叠率，缺省 5%)；行列数 = ceil((extent−sheet)/step)+1（ULP 级浮点 eps
1e-9 防多列）；网格中心对齐 extent 中心（过冲对称）。每幅 4 角 + 4 边中点
反投影 → WGS84 bbox——**8 点近似 bbox**（UTM 小幅与稠密采样逐位一致；aea
图幅边含中央经线时纬度极值可在边内点，欠报 ≤米级/纸面 ≤0.01mm，方向安全：
覆盖判据更保守、门 6 无漏洞）→ **反投影经度按请求西界分支展开**（近 180°
合法请求不被 PROJ 卷绕破坏并集覆盖判据）。
60° 硬切换动机是宽幅投影域（UTM 六度带高纬跨度不足），不是失真——[55,60)
UTM 失真 ≤0.14%，60–85° 用 aea 拟合标准纬线后 ≤6%。

### D4 上限口径：page_budget = 硬预算帽，截断不适用

网格页**联合保证并集覆盖**——砍页即破约。故网格模式消费
`min(page_budget, MAX_ATLAS_PAGES)` 为硬帽，超出 = `grid_too_many_sheets`
typed 拒绝并附**建议比例尺**（`target_scale × ceil(√(图幅数/帽))`，提示值）。
这与既有 driver 的「截断 + `atlas_truncated` 披露」是有意差异（全 driver 唯一
拒绝式预算语义），在工具文案与本文档双重披露。封面与索引页不计入成员页口径
（沿 0317 豁免先例）。

### D5 网格整饰与索引页（批量路径专属注入；同步链字节不变）

- **成员页整饰**：`compile_atlas_page` 增 kwargs `grid_sheet`——左下角最小
  整饰块（`图幅 A-01 · 1:50000` + `N:… S:… E:… W:…`）。注入源 = binding
  `grid_sheet`（planner 从 plan 逐幅投影；同时是页指纹输入——整饰内容变化
  必然轮换指纹）。同步 vector-pdf 路由与 golden 语料**字节不变**（注入全部
  kwargs 守卫，唯一生产调用点 = executor）。
- **索引页网格示意**：网格模式索引页在 page_compiler 层自绘 rows×cols 示意
  （每格 `render_inset_locator` 图幅缩略——与 0317 `_render_index_svg` 同一
  缩略生产者——+ `图幅 id · p页码`；格子位置 = 图幅 row/col 真实拓扑），
  复刻同一字节预算闸；`publication_export.py` 零改动，非网格索引页路径不变。
- **QA 第 6 门** `sheet_grid_complete`：请求网格时断言 ① 成员页数 = rows×cols；
  ② 并集覆盖请求范围（`union_covers_request` 独立复算，投影 + WGS84 双面）；
  ③ 每页邻接标注（binding）与分幅输出（`expected_neighbors` 行列封闭规则）
  逐页一致。未请求网格 = None（门不适用）。

### D6 网格 × G34 print_layout 互斥；网格 × local 互斥

- 文档带 `layout.print_layout` 时 G34 拥有版面（纸张覆写会替换网格请求页面
  尺寸，且页编译 G34 分支早退、无图幅整饰）——双语义并存产生「标注静默消失
  但门 6 仍过」的伪一致。故 typed 拒绝 `atlas_grid_conflicts_print_layout`
  （合并策略列为后续候选）。
- 网格页 = 整幅裁剪页（共享 spec 级分类）——`classification_scope=local` 与
  网格互斥（`atlas_local_requires_grid_shared`，先于 local→frames 检查）。

### D7 携带面（本波）

`AtlasJobSpec.atlas.grid_sheeting`（Python API）+ agent 工具 `export_atlas`
新可选参数 `grid_sheeting`（app/tools，不在禁区）。REST 提交路由
`_ALLOWED_POLICY_KEYS` 封闭白名单**本波不放行** `gridSheeting`（app/api/** 为
本目标禁区；REST 传 grid 键 = typed 400 `atlas_policy_invalid` 诚实拒绝）——
REST/UI 入口列为后续候选。

## 拒绝 / 披露码表

| 码 | 类别 | 语义 |
|---|---|---|
| `grid_crosses_antimeridian` | 拒绝 | W≥E：跨 180° 经线（或非法经度区间），请拆分 |
| `grid_extent_invalid` | 拒绝 | 纬度区间为空 / 值域越界 / 经度跨度 ≥180°（TM 反经线折叠）/ 投影非有限坐标 |
| `grid_polar_unsupported` | 拒绝 | \|lat\|>85（极区投影分幅不在能力域） |
| `grid_too_many_sheets` | 拒绝 | 图幅数 > min(page_budget, 20)；附建议比例尺；截断会破坏并集覆盖故不截断 |
| `grid_sheeting_invalid` | 拒绝 | 请求块形状非法（闭合词表 / 值域） |
| `grid_sheeting_requires_plan` | 拒绝 | grid 请求在场但调用方未传 sheets（绕过分幅规划） |
| `grid_sheeting_requires_atlas` | 拒绝 | grid_sheets 传入但无 atlas 策略 |
| `atlas_grid_conflicts_print_layout` | 拒绝 | grid × G34 作者计划互斥（D6） |
| `atlas_local_requires_grid_shared` | 拒绝 | grid × local 分级互斥（D6） |
| `grid_sheet_invalid` | 拒绝 | 图幅对象缺 sheet_id（防御；正常只接受 plan_grid_sheets 产物） |
| `grid_single_sheet` | 披露 | 单幅 ≥ 请求范围，退化为 1×1（诚实降级非错误） |
| `grid_zone_edge_distortion` | 披露 | bbox 角点距 UTM 中央经线 >3°（标称域外，失真仍 <0.2%） |
| `grid_sheet_count_mismatch` | QA 门 6 | 成员页数 ≠ rows×cols |
| `grid_coverage_insufficient` | QA 门 6 | 图幅并集未覆盖请求范围 |
| `grid_annotation_mismatch` | QA 门 6 | 页邻接标注 ≠ grid_sheeting 输出 |

## 边界（不做）

- **不做走廊分幅 / strip map**（沿线走廊的带状分幅是另一套几何问题）；
- **不做交互式分幅编辑**（格网由请求参数确定性派生，无手工拖拽）;
- **不做服务端 headless MapLibre 栅格画幅**（成员页走既有矢量编译链；
  栅格多画幅交互不在本域）;
- **不改** `mapspec_to_svg.py` / `mixed_map_export.py` / `publication_export.py`
  既有行为（网格整饰只经批量路径 kwargs 守卫注入）;
- **不改** `print_layout_authoring/pages.py` 分页语义（G34 作者计划与网格互斥，
  见 D6）;
- 不新增 HTTP 路由、不改 frontend/**（REST/UI 入口 = 后续候选，见 D7）。

## 机器锁定

- 纯函数 ≥6：`tests/cartography/atlas_batch/test_grid_sheeting.py`（行列数 /
  重叠步距 / 邻接闭合互逆 / 并集覆盖双面 + 近 180° 回归 / 拒绝码四族 +
  page_budget 硬帽 / 确定性逐字节 + 负零符号位 / 退化与带缘披露 + 投影选择 /
  请求模型闭合词表）；
- 批次级 ≥4 + 血缘：`tests/cartography/atlas_batch/test_grid_atlas_batch.py`
  （3×2 → 6 成员 + 索引过 6 门 + manifest grid 块；邻接标注逐页一致 + 篡改
  违规；超预算拒绝 + dry-run 同词表；无网格零变化；索引页血缘进
  generated_files 适配器数据源；索引页网格示意）。
