# DECISIONS — GOAL-20261204-P2 图集网格分幅

## D1 模型落位：`grid_sheeting.py` 自含（WP1 二选一裁决）

`GridSheetingRequest` / `GridSheet` / `GridSheetingPlan` 全部放 `app/services/atlas_batch/grid_sheeting.py`（不放 `print_layout_schema.py`）。理由：
- 目标书 WP1 明确「新增 app/services/atlas_batch/grid_sheeting.py 纯函数」——模型与算法同域自含，避免 G34 作者计划模型（print_layout_schema = 纸面版式作者语义）混入批次 job 请求语义；
- `AtlasPolicy` 若持 typed 模型会引入 lib→services 反向依赖（publication_ir 在 lib 层）。

## D2 请求块承载：`AtlasPolicy.grid_sheeting: Optional[Dict[str, Any]] = None`

与 `include_index` 同级（publication_ir.py）。dict 而非 typed 模型：规避 D1 的分层违例；**闭合形状校验延迟到规划期**——planner 用 `GridSheetingRequest.model_validate` 验证，未知键/越界值 → `MapSpecSchemaError`（typed 400 同词表）。缺省 None：旧 spec `extra="forbid"` 校验零变化；`atlas.model_dump()` 增加一个恒 None 键，幂等键全体一致平移、语义不变（回归锁定）。

## D3 网格页计划源：`plan_publication_pages` 加性参数，不动 pages.py

`plan_publication_pages(..., grid_sheets: Optional[List[Dict]] = None)`。网格请求在场但 sheets 缺席 → `grid_sheeting_requires_plan`（防止作者计划/其他调用方绕过分幅规划静默拿到 driver 页）。sheets 在场 → 成员页 = 图幅（bounds 驱动视口裁剪，走既有 `compile_publication_page` 的 `bounds=` 接缝），跳过 driver 分支；**封面/去重/索引插入/编号/G34 纸张覆写/component_ir 装配全复用**。`print_layout_authoring/pages.py` 分页语义零改动（目标书红线）。

## D4 网格页语义细节

- `page_id = sheet_id`（如 "A-01"；与 cover/index 保留字冲突时既有去重机制自动加后缀）；`title = f"图幅 {sheet_id}"`（标题含图幅 id；页头注入显示 `图册题 · 图幅 A-01`）。
- 无 filter/frame_index → `_page_effective_doc` 返回整文档 → 视口由 `bounds` 裁剪，要素计数 = 全部内联要素（与 frames 整幅页同口径）。
- `classification_scope=local` + grid → typed 拒绝 `atlas_local_requires_grid_shared`（网格页共享整幅分类，local 无意义）；driver 字段被网格请求取代（仅作历史键保留，行为：grid 在场时 driver 不参与分页）。

## D5 请求入口本波范围：agent 工具 + Python API；REST 白名单不动

验收红线禁改 `app/api/**`；`atlas_jobs.py` 的 `_ALLOWED_POLICY_KEYS` 封闭白名单本波不认识 grid 键（REST 提交 grid 请求 → typed 400 `atlas_policy_invalid`，属诚实拒绝而非静默丢弃）。本波承载面：
- `app/tools/atlas_export_tools.py` `export_atlas` 增可选 `grid_sheeting` dict 参数（app/tools/** 不在禁区，不在 #2354 占用面）；
- Python API（`build_atlas_job_spec` / `AtlasJobSpec(atlas={..., "grid_sheeting": {...}})`）。
REST 放行 `gridSheeting` 键列为后续候选（与 UI 入口同波）。

## D6 邻接标注的一致性口径（QA 第 6 门如何「逐页一致」）

page_compiler 注入源 = `binding.grid_sheet`（planner 从 `GridSheetingPlan` 逐幅投影）；QA 第 6 门比对 `binding.grid_sheet` ↔ `plan.grid` 逐幅（sheet_id 集、neighbors、并集覆盖）。即「标注内容 ↔ 分幅输出」经同一事实源闭环：编译器只消费 binding，QA 锁 binding 与 plan 一致 → SVG 上渲染的邻接必然与 grid_sheeting 输出一致。另加端到端测试直接解析成员页 SVG 文本断言邻接 id 在场（测试⑫），不依赖 QA 门间接推断。

## D7 索引页网格示意：page_compiler 层替换，publication_export 零改动

网格模式索引页在 `compile_atlas_page`（批量路径专属层）内自绘 rows×cols 示意 SVG（每格 `render_inset_locator` 缩略 + 图幅 id + 页码；缩略生产者与 #2348 同源），替换 `_render_index_svg` 输出并复刻同一字节预算闸。非网格索引页路径字节不变。`publication_export.py` / `mapspec_to_svg.py` / `mixed_map_export.py` 均不触碰（红线）。

## D8 投影选择规则（详见 ADR-0323；2026-12-04 几何审计后修订）

| 中心纬度 | 投影 | 参数 |
|---|---|---|
| \|lat\| < 60 | UTM 带 | zone=clamp(int((lon₀+180)/6)+1, 1, 60)；北/south 由中心纬符号；角点距中央经线 >3° 披露 `grid_zone_edge_distortion` |
| 60 ≤ \|lat\| ≤ 85 | Albers 等积 | `+proj=aea lat_0=φ₀ lon_0=λ₀ lat_1=S+span/6 lat_2=N−span/6`（标准纬线按 bbox 六分拟合，经典规则；宽带失真 ±9%→±6% 内），WGS84 |

审计修订（P0/P1 全部落地实测）：① 经度跨度 ≥180° → `grid_extent_invalid`（横向墨卡托反经线折叠/inf 病态）；② 投影角点 `isfinite` 守卫（belt-and-suspenders）；③ 反投影经度按请求西界分支展开（`W + ((lon−W+180) mod 360) − 180`）——合法近 180° 请求不被 PROJ 卷绕到 −180 侧导致并集覆盖判据打回；④ 行列数 eps=1e-9（无量纲，防 ULP 级浮点多出一整列）；⑤ 60° 硬切换动机是宽幅域而非失真（文档明示）。

## D9 数值与确定性（审计后修订）

- Transformer **每次现建**（全计划实测 0.65–0.8 ms，缓存无必要；模块零可变态）。pyproj 3.8/PROJ 9.8 跨进程逐位一致（审计实测）。
- 输出 round：投影米 3 位、WGS84 度 9 位，`round(v, nd) or 0.0` 归一化 `-0.0`（JSON 不得出现负零，符号位实测验证）。
- 采样点 = 4 角+4 边中点（审计实测与每边 2001 点稠密采样 bbox **逐位相同**）。
- 确定性口径：同机同 PROJ 构建；跨平台末位 ulp 不承诺（测试注明）。
- 确定性锁定：两次调用 JSON（sort_keys, ensure_ascii=False）逐字节相同由测试锁定。

## D10 manifest 披露

manifest `atlas` 增 `grid` 块（rows/cols/scale/projection/sheet_count/coverage_ok/disclosures），`qa` dump 增 `sheet_grid_complete`（None=未请求）。`_MAX_PAGES=22` 数值不变（= MAX_ATLAS_PAGES 20 + 封面 + 索引），注释口径改为「成员页（网格模式 = 图幅数）≤ MAX_ATLAS_PAGES」。逐页投影增 `grid_sheet`（图幅 id/行列/比例尺/邻接，provenance 面与 RENDER_EXPORT_PARITY 对齐）。

## D11（数据流审计裁决 2026-12-04）page_budget 在网格模式 = 硬预算帽

审计 P1：既有全 driver 按 `page_budget` 截断 + `atlas_truncated` 披露；网格路径若忽略预算，用户设 5 页会静默拿到 20 页。**网格页联合保证并集覆盖，截断即破约** —— 故网格模式消费 `min(page_budget, MAX_ATLAS_PAGES)` 为硬帽，超出 = `grid_too_many_sheets` typed 拒绝 + 附符合预算的建议比例尺（`plan_grid_sheets(request, max_sheets=...)`）。这与截断式 driver 的差异在 ADR/工具文案披露。

## D12（审计裁决）grid × G34 print_layout 互斥

文档带 `layout.print_layout` 时 G34 拥有版面：纸张覆写会替换网格请求页面尺寸、且页编译在 G34 分支早退（无图幅整饰）——双语义并存产生「标注静默消失但门 6 仍过」的伪一致。故 planner typed 拒绝（`atlas_grid_conflicts_print_layout`）：作者计划与网格分幅二选一。合并策略列为后续候选。

## D13（审计裁决，已确认安全面）

- qa dump / job_params 形状：全仓无精确形状断言（审计 C/D 逐点核过），加性字段零回归；
- 幂等键：`atlas.model_dump()` 增恒 None 键 → 部署瞬间旧 job 行不复用（一次性新建，无正确性问题），PR body 披露；
- 同步 vector-pdf 字节红线：`compile_atlas_page` 唯一生产调用点 = executor；注入全部 kwargs 守卫；
- 工具契约：`Optional[dict]` 参数出 schema 合法、不入 required；meta/audit4 契约测试不枚举 export_atlas 参数；
- MAX_ATLAS_PAGES 双定义点（print_layout_schema / atlas_layout 同值 20）：本域统一自 `print_layout_schema`（成员页口径定义点，pages.py 同源）。
