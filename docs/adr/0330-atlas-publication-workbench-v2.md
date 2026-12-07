# ADR-0330：图集出版工作台 v2——索引页 REST 放行 + 交互式分幅编辑 + 走廊分幅 + 独立索引图产品面

日期：2026-12-06 · 状态：已实现 · 关联：ADR-0323（网格分幅算法，零改动）、
ADR-0327（工作台入口）、ADR-0312/0313/0320/0322（出版导出与血缘/索引页口径）、
GOAL-20261206-P3

## 背景与问题

ADR-0323/0327 之后图集工作台停在「请求网格 → 提交」：

1. `includeIndex` 未放行（REST/UI 无法请求索引页，仅 agent 工具可）；
2. 分幅计划只读——多切一格/少一格只能改参数重排；
3. 带状产品（公路/河流/管线 strip map）无走廊分幅；
4. 索引页只是册内导航页，不能独立交付（图幅索引图是常见单页产品）。

## Decision

### D1 `includeIndex` 放行：camelCase 入口 + 单一生成判据

`_ALLOWED_POLICY_KEYS` 增加 `includeIndex`（camelCase 与既有键一致），映射
`AtlasPolicy.include_index`；伪布尔（字符串/数字）typed 400
`atlas_policy_invalid`（与 `includeCover` 同口径）。**生成判据不设第二套**：
成员页 ≥3 才生成、<3 不生成并如实披露（QA `index_page_skipped_few_members`），
REST 与 agent 工具/Python API 消费同一 `publication_ir` 判据。

### D2 计划编辑 = ops 序列重放，服务端是唯一权威

`edit_grid_plan(plan, op)` 纯函数（`grid_sheeting.py` 同域），op 词表封闭：
`merge_cells(ids)` / `split_cell(id, direction)` / `rename_sheet(id, new_id)` /
`disable_cell(id)`。提交载荷携带 **ops 序列**（`AtlasPolicy.grid_edits`）而非
编辑后计划 JSON——服务端依序重放（确定性纯函数），前端镜像只服务 UI 即时
反馈；不可信客户端计划永不直入。不变量与拒绝码：

- 合并：仅共享**正长度完整边**且并集恰为矩形铺贴（Σ面积 == 包络面积），
  否则 `grid_edit_non_adjacent`；合并格 id = 西北序第一员（确定性）；
- 拆分：原格中心二分（x/y），子格精确铺贴父格；超 `MAX_ATLAS_PAGES` 帽
  typed `grid_too_many_sheets`（构造前预检，不让 pydantic 裸异常逃逸）；
- 禁用：`GridSheet.disabled` 置位、**几何保留在计划内**（索引页灰显必需），
  从成员页与覆盖包络剔除；`union_covers_request` 过滤禁用格——内部单格禁用
  包络不变（覆盖如实通过、洞由 disabled 披露），整条边行/列禁用则包络收缩
  → 覆盖判据 fail-closed（该区域确实不出图，绝不假绿）；
- 编辑后：**几何邻接重算**（共享边/重叠带检测——重叠率网格下行列推导会
  撒谎）+ 行列「北→南带、带内西→东」确定性重排（(row,col) 恒唯一，索引页
  格位不塌缩）+ 披露 `grid_plan_edited`；操作目标含禁用格一律
  `grid_edit_disabled_overlap`；未知 id / 重名 / 字段缺失 `grid_edit_invalid`。
- QA 第 6 门改为「成员页数 == **启用格数**」（未编辑计划与 rows×cols 等值，
  既有测试零变化）；报告加性披露 `disabled_sheet_count`。

### D3 走廊分幅：测地里程 + 投影矩形，与网格同链

`corridor_sheeting.plan_corridor_sheets(centerline, width_m, scale, page,
overlap)`：中心线合法性（≥2 点、值域、shapely `is_simple` 非自交、零长、
跨 180°/极区）→ `corridor_invalid_line`；测地长 < 走廊宽 →
`corridor_too_short`；横向幅面 < 走廊宽 → `corridor_width_exceeds_page`；
超成员页预算 → `corridor_too_many_sheets`（附建议比例尺）。

- **里程/方位角全部 `pyproj.Geod(ellps="WGS84")`**（仓库科学口径：距离/方位
  为 WGS84 测地量——survey_sampling/crs_safety/moving_object 同源），不做
  投影后欧氏双轨制；投影（UTM 带）只用于图幅矩形构造与覆盖判据。
- 图幅 = 段站心 ± 沿线半长 ± 横向半宽的**旋转矩形**（投影面）；WGS84 bbox
  由 8 点采样反投影（rotated 矩形极值恒在角点——lat/lon 是投影坐标线性
  函数）；沿线**起点锚定**（里程桩惯例，非网格的中心对称）。
- 计划与网格**鸭子类型同构**（`CorridorSheetingPlan`：rows=1、col=里程序号、
  `S-001…` id、邻接=前后幅、`GridSheet.bearing_deg`=段 AZ12 方位角 round
  0.1°），复用同一条 `plan_publication_pages(grid_sheets=…)` 装配链 + QA 门 6
  （`request.bbox_wgs84` 为中心线包络属性）+ 页编译（整饰块追加
  `方位角 <az>°`）。
- **与网格互斥**：`grid_sheeting` XOR `corridor_sheeting`，双块并提 typed
  `atlas_sheeting_conflict`（REST 与 `validate_semantics` 双面守卫）；
  `grid_edits` 仅作用网格计划（走廊提交携带 → `grid_edits_requires_grid`）。
- 只读预览 `POST /atlas/jobs/preview-corridor`（与 preview-grid 同构响应，
  逐幅含 `bearing_deg`）。

### D4 索引图独立产品：计划快照渲染 + 三格式导出 + 血缘入账

- executor 完成时把分幅计划**加性快照**进 `result_summary.index_map_source`
  （mode/rows/cols/逐幅 bounds+disabled+bearing+page_number）——导出端点从
  快照渲染（**稳定历史**：不重规划，会话 spec 后续变更不使已交付图册的
  索引图漂移；禁用格灰显与方位角随快照保真）。
- `POST /api/v1/atlas/jobs/{job_id}/index-map`（fmt ∈ png|svg|pdf）：SVG =
  渲染原样；PDF = `assemble_pages_pdf` 单页（与图册同一 WeasyPrint 出版链
  与互斥域）；PNG = `rsvg-convert` 固定参数子进程（librsvg2-bin 系统依赖；
  无 shell、15s 超时、失败 typed 拒绝）。渲染器 = 册内索引页同一
  `render_grid_index_svg`（单一事实源）。
- 无快照（非分幅提交 / 成员页 <3 / 旧 job）→ typed 409
  `atlas_index_map_source_missing`（诚实披露而非静默空白页）；非属主 404。
- 血缘 `record_export_lineage` 进 `ref:export` 台账 +
  `result_summary.artifacts["index_map"]` 回填 → generated_files atlas
  适配器成员行（`atlas:{job}:index_map`，role=metadata）与 job 详情回显。

### D5 durable 参数脱敏与 `centerline` 词表（redaction 白名单）

durable job 参数落库经 `jobs/redaction.safe_parameters`：`coordinates` 在
`BULK_KEYS`（几何载荷摘要化 `{"__omitted__": key, "count": N}`）——而走廊
请求块必须**忠实落库**（executor 依参数重建 spec 重规划）。处置：请求键命名
`centerline`（全仓唯一、零碰撞）+ redaction **有界白名单**
（`BOUNDED_LIST_KEYS`：≤200 项 × 每项恰 2 数值 → 原样保留；形状不符
fail-closed 走既有截断）。模型帽 200 点：2 数值×200 ≈ 2.8KB JSON <
`MAX_PARAMETERS_BYTES` 8KB（双层体积保险）。REST 请求块校验器统一
`model_dump(mode='json')`（JSON 原生形态——pydantic 元组经
`Dict[str, Any]` 边界重序列化会产生 `{'__omitted__': …}` 伪影，实测）。

### D6 前端：面板内 DOM 编辑器 + 走廊模式 + 结果面板编辑态

- 编辑器在**表单面板内**（role=grid + roving tabindex + 方向键移动焦点 +
  Enter/Space 选中 + m/d 快捷键与工具栏按钮等价 + aria-selected/
  aria-disabled + 焦点环）——不动 MapLibre 命中检测（预览叠加层是画布
  图层，无 DOM 格子可点）。
- 走廊模式：范围东西向中线 = 中心线（诚实映射：表单不发明折线编辑器）+
  走廊宽度字段；编辑器仅网格模式（`grid_edits` 后端语义即网格限定）。
- 提交体：`grid_edits` ops 序列 + `includeIndex` 勾选；结果面板渲染
  编辑态（禁用行 `data-disabled` + 「已禁用」标注 + 摘要「已编辑」）与
  走廊摘要（mode/里程 km）+ **导出索引图三按钮**（typed 409/400 原因码
  aria-live 披露）。
- i18n：`atlasGrid` 命名空间加性 45 键（zh/en 同键集；编辑/导出/走廊/
  新拒绝码全走静态映射表，零模板串拼接——动态键棘轮基线内零新增）。

### D7 nightly 分诊与前端质量后续（WP5/WP6 证据见 planning BASELINE.md）

- full mock 本地复现（42 passed / 6 failed / 24 skipped）：j30（i18n 裸键
  `common.taskSupply.stateCompleted`）与 j7（重连气泡计数）经 **stash A/B
  取证为 master 既有缺陷**（修复面在 P4 禁改文件）→ 可执行修复单交 P4；
  其余 4 案复跑即绿（flaky，WebGL 长帧环境）。real 车道本机无 docker →
  两态取证修复单（j1 上传腿 15s 等待 / g48 job 状态 45s 等待断点）。
- 深层 a11y：reader 懒挂载 tab 纳入 axe 扫描（≥3 tab 硬断言，实测 4），
  暴露 2 处 serious 对比度（表格空态 opacity-60）→ 主题变量层修复
  （25 处 opacity 调光 → `text-ink-muted` AA 令牌）后四路由全零。
- i18n 动态键棘轮：扫描器枚举模板串键调用点（99 处 / 56 文件实测基线），
  只减不增；本目标新增代码零拼接。

## Consequences

- 既有提交/响应形状零变化（快照 +20 行纯加性：preview-corridor 与
  index-map 两端点块）；网格算法核心切分语义零改动（ADR-0323 纯函数不动，
  编辑操作叠加其上）。
- 索引图快照使导出与图册成品**永远一致**（哪怕会话后续被改）；代价是旧 job
  无快照不能补导出（typed 409 如实披露，重提交即可）。
- 走廊单排带状约束（rows=1）：多排走廊（宽度超页面）不是本能力域
  （`corridor_width_exceeds_page` typed 拒绝指引改参）。

## Verification（要点）

pytest atlas 全套 147+ passed（edit ≥12、corridor ≥9、index map ≥7、
includeIndex ≥5、redaction centerline ≥2）；QA 门 6 对合并/拆分/禁用三编辑
计划全绿（几何邻接 + 启用格数 + 覆盖包络过滤）；走廊 19.2km/2km @1:25000
A4 横 → 5 幅邻接闭合；PDF 含矢量内容流（pypdf）+ 血缘入账；
`test:a11y` 4 路由全零（deep-tabs=4）；j63「编辑→提交」与 j65 走廊
Playwright 通过（截图入库）。
