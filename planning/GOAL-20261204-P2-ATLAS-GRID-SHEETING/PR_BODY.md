# PR: feat(atlas-batch): 图集网格分幅（map series grid sheeting）+ 邻接图幅标注 + QA 第 6 门（ADR-0323）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261204-P2 任务书（增加功能 for 制图：`/goal-loop`，基线 `origin/master d73b0d47d` 2026-12-04）；决策记录 `docs/adr/0323-atlas-grid-sheeting.md`；用户指南 `docs/user-guide/atlas-grid-sheeting.md`。
- Baseline：`origin/master @ d73b0d47d`（2026-12-04，执行时实测；与任务书快照比对：**无漂移**——开局 `git log origin/master -1` 与任务书基线一致）。
- Dedup：open PR 仅 #2354（support-transform，39 文件），与本目标**零交集**（含 `app/tools/__init__.py` 未触碰；`git diff --name-only origin/master` 核对）。P1 波占 CHANGELOG/README/docs/adr 既有文件——本目标不改这些（ADR-0323 为新文件）；P3/P4/P5 占用面零交集。#2348 索引页能力**复用不重造**（缩略生产者 `render_inset_locator`、成员页口径、字节预算闸）。

## 根因与证据（Problem Evidence）

1. 图集批次分页来源是 `publication_ir.plan_publication_pages` 五驱动（frames/category/feature/time/product），每页语义 =「数据子集」；**按地理格网切规则图幅**（统一比例尺/页面/邻接的系列图幅产品）无表达面——category 页 bbox 是数据拟合的，不是格网的（`app/lib/cartography/publication_ir.py:76` AtlasPolicy 词表）。
2. `app/services/print_layout_authoring/pages.py:1-5` 明示 G34 **不新增**网格分幅算法——分幅必须落在 atlas 层（本实现遵守）。
3. 图幅产品的核心整饰（图幅编号 A-01、比例尺、四向邻接图幅号）与网格示意索引页无注入点；QA 只有 5 门（`app/services/atlas_batch/qa.py`），网格完备性无门。

## 改动清单（Architecture & Files）

- **WP1 分幅纯函数**：新增 `app/services/atlas_batch/grid_sheeting.py`——`plan_grid_sheets(request, *, max_sheets)`：请求 bbox → 投影选择（|中心纬|<60 UTM 带 clamp 1..60；60–85° Albers 等积、标准纬线按 bbox 六分拟合）→ 投影 extent → 单幅实地尺寸（可用幅面×比例尺）→ 步距 = 幅×(1−重叠率)、eps=1e-9 防浮点多列 → 网格中心对齐 → 4 角+4 边中点反投影（与 2001 点稠密采样 bbox 逐位一致）→ WGS84 bbox（8 点近似 bbox；**经度按请求西界分支展开**，近 180° 合法请求不被 PROJ 卷绕）→ 邻接（行列封闭规则 `expected_neighbors`）→ 覆盖双面校验（投影+WGS84）。纯函数：无时钟/随机/IO/模块级可变态（Transformer 每次现建，全计划 <1ms）；`-0.0` 归一化；typed 拒绝（`grid_crosses_antimeridian`/`grid_polar_unsupported`/`grid_extent_invalid`/`grid_too_many_sheets` 附建议比例尺）+ 退化披露（`grid_single_sheet`/`grid_zone_edge_distortion`）。
- **WP2 计划源**：`AtlasPolicy.grid_sheeting: Optional[Dict[str, Any]] = None`（与 `include_index` 同级；缺省 None = 旧计划零变化；闭合词表在规划期由 `GridSheetingRequest.model_validate` typed 校验，lib 层不反向依赖 services）。`plan_publication_pages(..., grid_sheets=)`：请求在场但 sheets 缺席 → `grid_sheeting_requires_plan` 拒绝；sheets 在场 → 成员页 = 图幅（bounds 驱动视口裁剪走既有接缝），封面/去重/索引插入/编号/G34 覆写/component_ir 全复用。planner：先 `plan_grid_sheets`（预算帽 = `min(page_budget, MAX_ATLAS_PAGES)`，**网格超限拒绝而非截断**——截断破坏并集覆盖）再传入；binding 增 `grid_sheet` 身份（编译注入源 + 门 6 判据 + 页指纹输入，仅网格页有该键）。互斥 typed 拒绝：grid × G34 print_layout（`atlas_grid_conflicts_print_layout`）、grid × local 分级（`atlas_local_requires_grid_shared`）。
- **WP2 页编译**：`compile_atlas_page` 增 kwargs `grid_sheet`/`grid_index`（缺席 = 原路径字节不变）：成员页左下角最小整饰块（`图幅 A-01 · 1:50000` + `N/S/E/W 邻接`，XML 转义）；索引页网格模式自绘 rows×cols 示意（每格 `render_inset_locator` 缩略 + `图幅 id · p页码`，复刻同一字节预算闸）——`publication_export.py` **零改动**，缩略生产者与 #2348 同源。
- **WP3 QA 门 6**：`qa.py` 增 `sheet_grid_complete: Optional[bool]` 与 `verify_sheet_grid`（① 成员页数 = rows×cols；② `union_covers_request` 独立复算覆盖；③ 每页邻接标注与分幅输出逐页一致）。executor 在门 5 后调用；未请求网格 = None。
- **WP3 manifest**：`atlas.grid_sheeting` 披露块（rows/cols/scale/projection/sheet_count/coverage/disclosures）+ 逐页 `grid_sheet` 身份 + `_MAX_PAGES` 口径注释（成员页 = 图幅数 ≤ MAX_ATLAS_PAGES，封面/索引不计）。
- **携带面**：agent 工具 `export_atlas` 增可选参数 `grid_sheeting`（app/tools 不在禁区）；REST `_ALLOWED_POLICY_KEYS` 白名单本波不放行（app/api/** 为任务书禁区；REST 传 grid 键 = typed 400 诚实拒绝，UI/REST 入口为后续候选）。
- 新增：`app/services/atlas_batch/grid_sheeting.py`、`tests/cartography/atlas_batch/test_grid_sheeting.py`（8 用例）、`tests/cartography/atlas_batch/test_grid_atlas_batch.py`（6 用例）、`docs/adr/0323-atlas-grid-sheeting.md`（Status: 已实现）、`docs/user-guide/atlas-grid-sheeting.md`、`planning/GOAL-20261204-P2-ATLAS-GRID-SHEETING/`（含 3×2 导出产物）。
- 修改：`app/lib/cartography/publication_ir.py`（字段+参数+`_grid_sheet_pages`）、`app/lib/cartography/atlas_job_spec.py`（互斥校验）、`app/services/atlas_batch/{planner,page_compiler,qa,executor,manifest}.py`、`app/tools/atlas_export_tools.py`（可选参数+描述）、`docs/cartography/RENDER_EXPORT_PARITY.md`（图幅整饰行 + Atlas 回执链补注，2 行）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/cartography/atlas_batch --no-cov -q` → **90 passed**（既有 76 全绿 + 新增 14）。
  新增用例名单：纯函数 `test_rows_cols_scale_with_extent_and_scale` / `test_overlap_step_and_shared_band` / `test_neighbors_closed_by_index` / `test_union_covers_request_both_planes` / `test_rejection_codes` / `test_deterministic_json_bytes_and_no_negative_zero` / `test_single_sheet_degrade_and_zone_edge_disclosure` / `test_request_model_bounds_and_closed_vocabulary`；批次级 `test_grid_3x2_six_members_plus_index_pass_all_gates` / `test_grid_annotations_match_sheeting_plan_page_by_page` / `test_grid_too_many_sheets_rejected_with_code` / `test_no_grid_request_zero_change` / `test_grid_index_lineage_into_generated_files_adapter` / `test_grid_index_page_renders_sheet_grid`。
- 关键 Oracle 连续两遍：`pytest tests/cartography/atlas_batch/test_grid_sheeting.py tests/cartography/atlas_batch/test_grid_atlas_batch.py --no-cov -q` → 两遍均 **14 passed**。
- `ruff check app/ tests/ main.py manage.py` → 退出码 0。
- 3×2 网格端到端导出（合成数据 simulated；规划/编译/WeasyPrint 组装/QA/落盘全真实）：8 页 = cover + index + A-01..A-03 + B-01..B-03；`qa.passed=true`、`sheet_grid_complete=true`、`index_page_present=true`、6 门零违规；manifest grid 块 `{rows:2, cols:3, scale:50000, projection:+proj=utm +zone=48, sheet_count:6, coverage_ok:true}`。
  产物：`planning/GOAL-20261204-P2-ATLAS-GRID-SHEETING/artifacts/grid_3x2_atlas.pdf`（230 KB）+ `grid_3x2_atlas.manifest.json`。
- 回归：`pytest tests/cartography --no-cov -q -p no:cacheprovider -m "not perf and not real_services"` → **4420 passed / 8 failed / 6 skipped / 2 xfailed**；8 个失败**全部在干净 master（`d73b0d47d`，独立 worktree `../wt-baseline-check`）同口径复现**——均为基线既有失败（test_carto_ir_corpus_v1[scale_portrayal_cases]、test_catalog_docs_fresh、test_component_variants_v3/v4 ×3、test_label_authoring_model、test_memory_governance ×2），与本目标改动域（atlas_batch/print_layout_schema 接缝）无交集 → **零新增失败**。
- 边界核对：`git diff --name-only origin/master | grep -E 'publication_export|mapspec_to_svg|mixed_map_export|pages\.py|CHANGELOG|README|api-docs|app/api/|frontend/|snapshots|endpoint-scope'` → 0 命中；`git diff --check origin/master` → 通过。

## Review 意见与清偿（Independent Review）

- 开局审计 ×2（只读 subagent，独立于实现）：
  - 数据流审计：无 P0；P1 ×1（page_budget 被静默忽略）→ **已清偿**（D11：网格预算帽拒绝式 `plan_grid_sheets(max_sheets=min(page_budget, MAX_ATLAS_PAGES))`，覆盖测试 `test_grid_too_many_sheets_rejected_with_code`）；P2 ×5 → G34 互斥 typed 拒绝（D12，实测验证）、manifest 逐页 grid 投影、幂等键平移披露（本节风险栏）等全部处理或披露。
  - 几何审计（pyproj/PROJ 实测）：**P0 ×2**（经度跨度 ≥180° 墨卡托折叠病态；反投影经线卷绕使合法近 180° 计划被自家覆盖判据打回）→ **已清偿**（`grid_extent_invalid` 跨度守卫 + isfinite 守卫 + `_unwrap_lon` 分支展开；审计病态用例逐条复验通过）；P1 ×3（aea 标准纬线拟合 / `-0.0` JSON 污染 / 缓存无必要）→ **已清偿**（D8/D9 修订，符号位负零测试锁定）；P2（带缘披露等）→ 已落地。
- 独立对抗 review（实现完成后，只读 subagent #3，实测探针 4 轮 + 回归 3 批）：**0 P0 / 0 P1 / 4 P2** → 全部随 PR 清偿：
  - `P2-1 采样充分性声明不实`（「与 2001 点稠密采样逐位一致」被 aea 边内点极值证伪，欠报 ≤米级/纸面 ≤0.01mm、方向安全）→ ADR/代码注释/PR body 改为如实「8 点近似 bbox + 欠报方向安全」措辞；
  - `P2-2 union_covers_request 空 sheets 裸 ValueError` → 空 sheets 判 False（fail-closed），注释声明防御面；
  - `P2-3 用户指南「提交期即拒绝」对 agent 工具入口不成立`（工具无 dry-run，job 立项后 worker 规划期 typed 失败）→ 指南改为按入口时序的如实描述；
  - `P2-4 lib 层守卫不对称`（grid_sheets 在场而请求块缺席 → 静默缺省纸张）→ `plan_publication_pages` 补对称 typed 拒绝 `grid_sheeting_requires_request`（全调用方枚举核实仅 planner 传 sheets，零回归面）。
  - 另两处微瑕（指南索引页未提 `include_index`、页尺寸 `>10` 开区间）→ 同步修正。
  - 结论：**ACCEPT（清偿后）**。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全加性。`AtlasPolicy` 新字段缺省 None（`extra="forbid"` 旧文档校验零变化）；`plan_publication_pages` 新参数缺省 None；`compile_atlas_page` 新 kwargs 缺省 None；QA/manifest 新字段 None。既有 IR golden / 同步 vector-pdf 字节 / 页缓存指纹（非网格页投影不含新键）零变化（既有 76 测试全绿锁定）。
- 幂等键平移（披露）：`atlas.model_dump()` 增恒 None 键 → 部署瞬间 pre-deploy 的 atlas job 行不再被同参提交复用（一次性新建 job 行，无正确性问题）。
- 回滚方式：revert 单 commit 即全量回退（无 env 开关——网格为显式 opt-in 请求，缺省路径不可达；不加 flag 保持零常驻分支）。
- 残余风险：REST/UI 入口未放行（app/api/** 为本目标禁区，typed 400 拒绝，后续候选）；跨平台浮点末位 ulp 不承诺（同机同 PROJ 构建确定性成立，测试口径注明）。

## Out of Scope

- 走廊分幅 / strip map、交互式分幅编辑、服务端 headless MapLibre、栅格多画幅交互（ADR-0323 边界）。
- REST `gridSheeting` 白名单放行与 UI 入口（后续候选，与 frontend 同波）。
- CHANGELOG.md / README.md（P1 波所有）；`.goal-loop-ledger.md` 未触碰（本目标专属 LEDGER 在 planning 目录）。
- UBIQUITOUS_LANGUAGE.md：无图集术语（任务书条件「若有则补」不成立）→ 未改。
