# PLAN — GOAL-20261207-P3 图集出版工作台 v3

执行顺序（每轮单一改动 + 亲自验证；几何两项先行拿审计校准，前端收尾）：

## 批次 A：后端几何与契约（WP1→WP2→WP3→WP4→WP5）

1. **WP1** `grid_sheeting.py`：`GridSheetingRequest.polygon_wgs84`（可选，`List[Tuple[float,float]]`，≥3 点 ≤64 点）；
   - 校验：`grid_polygon_invalid`（<3 点 / 自交 / 零面积 / 坐标越域 / 跨 180°）、`grid_polygon_too_small`（裁剪后 0 格）；
   - 语义：polygon 在场 = bbox 语义升级为「bbox 取 polygon 包络」（投影选择/网格铺铺不变），裁剪层在网格生成后逐格判定：
     - 格心在多边形内 → 保留；
     - 格心在外但 ∩面积/格面积 ≥0.3 → 保留 + `grid_cells_clipped` 披露；
     - 否则剔除（disabled=False 直接从 sheets 剔除，与 disable_cell 的「保留灰显」语义区分）。
   - 面积与包含判定在**投影面**（格是投影矩形，shapely Polygon 精确布尔；同版本 GEOS 确定性）。
   - `union_covers_request`：polygon 模式下覆盖判据改为「多边形 ∩ 启用格并集 ≥ 多边形面积 × 0.999」（投影面 shapely 复算）；bbox 模式原判据不变。
   - REST：preview-grid / 提交面放行 `polygon`（`_grid_sheeting_from_request` 已经 model_validate 全量透传，无需新键）。
   - 前端：绘制工具 3 按钮（开始绘制/清除/重绘）+ MapLibre click 收顶点 + GeoJSON source 预览 + 提交并入 grid_sheeting 块。
2. **WP2** `corridor_sheeting.py`：宽度 > across_m 不再拒绝 → `n_rows = ceil(width / across)`；排间零重叠相贴、中心对称展开（排 i 偏移 = (i − (n_rows−1)/2)·across）；每排独立里程序号 `S-<row>-<seq>`（row 1 起、seq 3 位）；GridSheet row=排号−1、col=排内 seq−1；邻接 e/w=排内前后、n/s=同 seq 相邻排；`corridor_width_exceeds_page` 拒绝码移除（保留码词表处披露性注释）；页编译走廊标注加「排 r/n」（binding bearing 线同款注入）；QA 门 6 查表 (row,col) 与 `_corridor_coverage_ok` 多排化；`CorridorSheetingPlan.rows` 上限改为 le=MAX_ATLAS_PAGES。
3. **WP3** `AtlasPolicy.label_overrides: Optional[Dict[str, Dict[str, str]]]`（键=图幅 id ≤20 项，值 {title?, subtitle?, note?} 各 ≤200/160/400 字）；
   - planner：pub_ir 页 title 覆写（model_copy 重排 pages）+ binding 投影加 `label_overrides` 键（title 变化自然轮换页指纹——缓存正确性）；
   - page_compiler：`compile_atlas_page` 新参 `label_override` → header 注入覆写 title、subtitle 追加第二行、note 注入左下注记块；
   - QA 第 7 门 `verify_label_overrides(report, bindings, *, label_overrides, grid_plan)`：引用图幅必须存在（含禁用格禁改）、覆写后 title 非空；违规码 `label_override_unknown_sheet` / `label_override_empty_title` / `label_override_disabled_sheet`；report 加 `label_overrides_consistent: Optional[bool]`；
   - REST：`_ALLOWED_POLICY_KEYS` + `label_overrides`，typed 校验 `_label_overrides_from_request`。
4. **WP4** 新 `app/services/atlas_batch/preflight.py`：`run_preflight(spec, document) -> PreflightReport`；checks 闭合词表：
   - `fonts_available`（fontconfig 查 Noto Sans CJK，进程内缓存）；
   - `page_budget_ok`（dry-run 页数 ≤ budget）；
   - `dem_available`（含晕渲/hillshade 层时源可解析，无晕渲 = not_applicable）；
   - `index_request_valid`（include_index 成员 ≥3 或如实 not_applicable）；
   - `sheeting_exclusive`（grid/corridor 互斥）；
   - `sheet_count_ok`（启用格 ≤ min(budget, MAX)）。
   - `PreflightReport {ok: bool, checks: [{id, status(ok|failed|not_applicable), detail}], checked_at 字段无（确定性）}`；
   - REST：`POST /api/v1/atlas/jobs/preflight`（同提交请求形状，返回报告；200 恒——失败在 checks 里，不在 HTTP 层）；契约登记（快照重生成）；
   - QA 第 8 门：executor 渲染前跑 preflight，`preflight_passed: Optional[bool]` 入 report，失败 → typed `atlas_preflight_failed`。
5. **WP5** `index_map.py` / `page_compiler.py`：`render_grid_index_svg` 增强参数 `embellish: bool`（册内索引页 False 保持字节不变；独立索引图 True）：
   - 图例（网格/走廊/禁用格三色样 + 文本）、比例尺（由 scale + bounds 宽度换算）、指北针（简单 N 箭头）、图幅清单表（id / 页码 / 范围 W-S-E-N，行数 = 图幅数，超 18 行分栏）；
   - 三格式共用同一 SVG（png 光栅化 / pdf 组装），自动全部增强。

## 批次 B：nightly 与 i18n（WP7→WP6）

6. **WP7** `quality-e2e.yml` full 车道 j61 worker 隔离（playwright.config.ts 禁改 → YAML 层：j61 单独一步 `--grep` 排除 + 独立 `--grep` 单 worker 步骤，或 projects 层已是 config 定义的则用 env grep）——以读到的实际 workflow 为准落最小改动；j30 缺键 `common.taskSupply.stateCompleted` 补进 `frontend/lib/i18n/messages.ts` common catalog；j7 chat 流重连去重（`components/chat/**` 最小面）；相关 messages JSON 补键。
7. **WP6** real 车道：无 docker → 按 v2 BASELINE 修复单静态取证（e99fd986 两态 diff：execution_engine/plan_orchestrator/georeferencing_tools）+ 旅程断言两态口径改造（显式常量+注释）+ mock 车道 j1/g48 同路径通过为口径，如实披露。

## 批次 C：前端质量与旅程（WP8→WP9→WP1 前端）

8. **WP8** 对比度 moderate 清零（`test:a11y` 实测驱动）、i18n 动态键拼接点静态化/白名单化、`/p/[code]` a11y 全 tab 扩展。
9. **WP9** `j66-atlas-draw-grid.journey.ts`、`j67-atlas-corridor-rows.journey.ts` + registry.ts 末尾 +2 行。
10. **WP1 前端**绘制工具（见批次 A 第 1 条前端项，与 WP9 j66 联调）。

## 批次 D：文档与终验（WP10 + Oracle）

11. ADR-0333、用户指南 atlas-grid-sheeting.md 补节、UBIQUITOUS_LANGUAGE.md 词表 4 条。
12. 终验清单逐条跑（含契约快照重生成、两遍 test:ci、build、review、PR）。
