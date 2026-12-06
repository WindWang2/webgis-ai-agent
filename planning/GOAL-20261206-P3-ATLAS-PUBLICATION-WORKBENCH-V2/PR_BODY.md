# PR: feat(atlas): p3 图集出版工作台 v2——索引页 REST 放行 + 交互式分幅编辑 + 走廊分幅 + 独立索引图 + nightly 诊断 + 前端质量后续（ADR-0330）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261206-P3 任务书（增加功能 for 制图 / WebGIS，`/goal-loop`，
  基线 `origin/master c8b93d7b4` 2026-12-06）；前置 = #2360（ADR-0327 网格工作台），
  其 PR_BODY 明列「includeIndex 未放行 / 走廊 / 编辑 / 独立索引图」为后续候选。
- Baseline：`origin/master @ c8b93d7b4`（2026-12-06，#2364 合并点；开局 fetch 实测**无漂移**）。
- Dedup：open PR 检查时为 **0**；并行波占用面核对见
  `planning/GOAL-20261206-P3-ATLAS-PUBLICATION-WORKBENCH-V2/DEDUP_MATRIX.md`
  （P1 占 workflows/tests-quality/派生快照基线、P2 占后端分片测试、P4 占
  workflow_runtime+chat+j64+messages.ts、P5 占 Pi/用量——本目标零交集）；
  ADR-0330 空闲实测（当时最大 0329）。

## 根因与证据（Problem Evidence）

1. **REST 无法请求索引页**：`app/api/routes/atlas_jobs.py` `_ALLOWED_POLICY_KEYS`
   不含 `includeIndex`（camelCase 键族）——REST/UI 传键 = typed 400；仅
   agent 工具/Python API 可经 `AtlasPolicy.include_index` 请求。
2. **分幅计划只读**：`grid_sheeting.py` 只有 `plan_grid_sheets`（无编辑面）；
   `git grep -i "strip.?map|corridor"` 在 `app/services/atlas_batch` 与
   `app/lib/cartography` **0 命中**；QA 门 6 硬绑 `rows*cols`，无编辑语义。
3. **索引页不可独立交付**：索引页只是册内导航页（`publication_ir.py:656`
   插入位），无导出通道。
4. **nightly 旅程红**：run 47639661195（`e99fd986`）real j1 22.3s 超时 /
   g48 46.6s 失败 / full mock 失败清单未知——本 PR 完成本地复现与分诊
   （见 BASELINE.md：full mock 6 失败中 2 案经 stash A/B 实证 master 既有
   缺陷并留 P4 修复单、4 案 flaky；real 面留两态取证修复单）。
5. **a11y 深层盲区**：reader 页 tab 条件渲染（`reader-view.tsx:418/491/546/594`）
   ——axe 默认态只扫 legend tab；深层 DOM 的对比度缺陷不可见（实测暴露
   2 处 serious）。

## 改动清单（Architecture & Files）

- **WP1 REST includeIndex**（`atlas_jobs.py`）：白名单 + `includeIndex`
  （伪布尔 typed 400 同 includeCover）→ `include_index`；生成判据单一
  （publication_ir 成员页 ≥3），REST 不设第二阈值；测试 ×5。
- **WP2 交互式分幅编辑**：`grid_sheeting.py` 加 `GridSheet.disabled` /
  `bearing_deg` 字段 + `GridPlanEditOp` / `edit_grid_plan` 纯函数
  （merge=共享完整边且并集矩形铺贴、split=中心二分+帽预检、rename、disable=
  保留几何不出页）+ 编辑后**几何邻接重算**与行列确定性重排 +
  `grid_plan_edited` 披露；`union_covers_request` 过滤禁用格（内部禁用包络
  不变、整边禁用 fail-closed）；QA 门 6 改**启用格数** + `disabled_sheet_count`
  披露；`AtlasPolicy.grid_edits` + planner 依序重放（`grid_edits_requires_grid`
  守卫）；REST `grid_edits` typed 校验；前端 `grid-sheet-model.ts` 镜像 +
  面板内 DOM 编辑器（role=grid / roving tabindex / 方向键+Enter+m+d 键盘 /
  aria-selected / 焦点环）+ 提交载荷带 ops 序列；测试 ×12 纯函数 + ×6 REST
  + ×9 vitest。
- **WP3 走廊分幅**：新 `corridor_sheeting.py`（Geod 测地里程/AZ12 方位角 +
  UTM 旋转矩形 + 8 点反投影 bbox + `S-001…` 邻接 + 三拒绝码 + 宽度超页
  `corridor_width_exceeds_page`）；`CorridorSheetingPlan` 与网格鸭子类型同构
  （rows=1/col=里程序），复用同一条 `plan_publication_pages(grid_sheets=…)`
  + QA 门 6 + manifest + 页编译（方位角整饰行）；REST
  `corridor_sheeting` 块 + `preview-corridor` + 互斥 `atlas_sheeting_conflict`；
  **redaction 碰撞修复**：请求键命名 `centerline`（`coordinates` 在
  `jobs/redaction.BULK_KEYS` 会被摘要化 → executor 重建 spec 损坏，探针实证）
  + `BOUNDED_LIST_KEYS` 有界白名单（≤200×2 数值原样保留、fail-closed）+
  模型帽 200 点；测试 ×9 纯函数 + ×7 REST + ×2 redaction。
- **WP4 独立索引图**：executor 完成时 `result_summary.index_map_source`
  计划快照（稳定历史；含禁用格/方位角）+ 新 `atlas_batch/index_map.py`
  （同一渲染器 `render_grid_index_svg`；PDF=assemble_pages_pdf / PNG=
  rsvg-convert 固定参数子进程 / SVG 原样）+ `POST /atlas/jobs/{id}/index-map`
  （属主 404 / 无快照 409 typed / fmt 400）+ `record_export_lineage` 血缘 +
  `artifacts["index_map"]` 回填 + 详情回显 + generated_files 适配器成员行
  `atlas:{job}:index_map`；测试 ×7。
- **WP5 nightly 诊断**（不改 workflows/旅程，产出证据与修复单进
  `planning/.../BASELINE.md`）：full mock 本地复现（42P/6F/24S）；j30
  （i18n 裸键 `common.taskSupply.stateCompleted`）与 j7（重连气泡计数）
  **stash A/B 实证 master 既有** → P4 可执行修复单；4 案 flaky（WebGL
  长帧）；real 车道本机无 docker → j1（上传腿 15s 等待）/g48（45s job
  状态等待）断点级修复单 + 两态取证命令。
- **WP6 前端质量**：`smoke.axe.ts` 深层 reader-tab 扫描（≥3 tab 硬断言 +
  (ruleId,target) 去重联合）+ `color-contrast` 命中统计行；`reader-view.tsx`
  25 处 opacity 调光文本 → AA 令牌 `text-ink-muted`（修复前 serious ×2 →
  修复后四路由全零 = 100% 收敛）；表单错误文本 `text-red-500` →
  `var(--critical)`；i18n 动态键棘轮：`key-refs.mjs` 扫描器枚举模板串键
  调用点（**99 处 / 56 文件**实测基线，translator 感知）+ 配额只减不增
  测试（本目标新增代码零拼接）。
- **WP7 文档**：`docs/adr/0330-atlas-publication-workbench-v2.md`（Status: 已实现）；
  用户指南补「编辑图幅 / 走廊分幅 / 导出索引图」三节 + 过时边界修订；
  `UBIQUITOUS_LANGUAGE.md` 补 ADR-0330 词表 6 条。
- 契约加性刷新：`tests/quality/snapshots/api_contract_fields.json`
  （**+20 行纯加性**：`preview-corridor` 与 `index-map` 两端点块；
  `API_CONTRACT_FIELDS_UPDATE=1` 再生成，无 env 复跑 1 passed）——P1 的
  派生快照基线若并行前移，rebase 后按同口径重刷。
- 新增：`app/services/atlas_batch/{corridor_sheeting,index_map}.py`、
  `frontend/components/atlas/grid-editor.test.tsx`、
  `frontend/e2e/journeys/j65-atlas-corridor.journey.ts`、
  `tests/unit/atlas_batch/{test_atlas_jobs_index,test_atlas_jobs_edits,
  test_atlas_jobs_corridor,test_atlas_jobs_index_map}.py`、
  `tests/cartography/atlas_batch/{test_grid_plan_edit,test_corridor_sheeting}.py`、
  ADR/截图/planning 七件套。
- 修改：`app/api/routes/atlas_jobs.py`、`app/lib/cartography/{atlas_job_spec,
  publication_ir}.py`、`app/services/atlas_batch/{grid_sheeting,planner,qa,
  executor,page_compiler}.py`、`app/services/generated_files/producers.py`、
  `app/services/jobs/redaction.py`（白名单 +2 键）、`frontend/lib/api/atlas-jobs.ts`、
  `frontend/components/atlas/*`（4 文件）、`frontend/app/p/[code]/reader-view.tsx`
  （仅调光类名）、`frontend/e2e/a11y/smoke.axe.ts`、
  `frontend/e2e/journeys/j63-atlas-grid.journey.ts`（编辑→提交扩展）、
  `frontend/e2e/helpers/registry.ts`（**末尾追加 1 行** j65）、
  `frontend/messages/{zh-CN,en-US}/atlasGrid.json`（只加键）、
  `frontend/test/i18n/{key-refs.mjs,key-completeness.test.ts}`、
  `tests/jobs/test_job_redaction_progress.py`（+2 用例）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q`
  → **147 passed**（101 既有全绿 + 46 新增；分布：includeIndex REST ×5、
  edit_grid_plan ×12、grid_edits REST ×6、corridor 纯函数 ×9、corridor REST
  ×7、index map ×7）。用例名：`test_grid_plan_edit.py`
  （test_merge_adjacent_same_row_keeps_union_and_gate6 /
  test_merge_non_adjacent_typed_rejected / test_merge_vertical_neighbors_geometric /
  test_split_cell_bisects_and_gate6 / test_split_cap_typed_rejected /
  test_rename_sheet_updates_references / test_rename_conflict_typed_rejected /
  test_disable_interior_cell_keeps_coverage_and_discloses /
  test_disable_edge_band_fails_coverage / test_disable_overlap_typed_rejected /
  test_edit_deterministic_byte_identical / test_row_col_unique_after_all_edits）、
  `test_corridor_sheeting.py`
  （test_corridor_20km_2km_produces_five_adjacent_sheets /
  test_corridor_overlap_ratio_widens_coverage / test_corridor_too_short_typed_rejected /
  test_corridor_too_many_sheets_typed_rejected_with_suggestion /
  test_corridor_invalid_line_typed_rejected / test_corridor_width_exceeds_page_typed_rejected /
  test_corridor_deterministic_byte_identical / test_corridor_plan_passes_qa_gate6 /
  test_corridor_qa_gate6_detects_annotation_tamper）。
- **QA 第 6 门对合并/拆分/禁用三编辑计划全绿**：上列
  test_merge_adjacent_* / test_split_cell_bisects_and_gate6 /
  test_disable_interior_cell_keeps_coverage_and_discloses 直连
  `verify_sheet_grid`（几何邻接 + 启用格数 + 覆盖包络过滤三断言）；
  REST 端到端 `test_grid_edits_end_to_end_job_runs_gate6`（eager 执行面）。
- **走廊 19.2km/2km 宽合成中心线 @1:25,000（提交面）→ ≥5 幅且邻接闭合**
  （e/w 前后互指 + 端幅外侧 None + 方位角 ≈90°）；三拒绝码 + 互斥 400
  （`test_corridor_grid_mutual_exclusion_typed_400` 等）全绿。
- **索引图 PDF**：`test_index_map_pdf_export_with_vector_content`（pypdf
  单页 + 内容流 >200B 矢量指令 + 属主 sidecar）；血缘
  `test_index_map_lineage_and_adapter_projection`（artifacts 回填 + 详情回显
  + `_atlas_member_defs` 投影含 index_map）。
- `cd frontend && pnpm run lint` → 退出码 0；`pnpm run typecheck` → 0；
  `pnpm vitest run components/atlas test/i18n/key-completeness.test.ts` →
  **33 passed**（编辑器 11 + 既有 11 + i18n 棘轮 11）；
  `pnpm vitest run tests/e2e-lanes/changed-lanes.test.ts` → 19 passed
  （journey disk ⊆ registry 双向门禁）。
- `E2E_MODE=mock pnpm exec playwright test e2e/journeys/j63-atlas-grid.journey.ts
  e2e/journeys/j65-atlas-corridor.journey.ts --project=journeys --workers=1`
  → **2 passed**（两遍一致：4.3m→11.7s→14.3s 三次全绿）；j63 断言提交体
  `grid_edits=[merge,disable]` 与结果面板「已编辑/已禁用」；j65 断言
  `corridor_sheeting`（centerline/width/scale）与 S-xxx 面板；截图
  `docs/assets/adr-0327-grid-workbench.png`、`docs/assets/adr-0330-corridor-journey.png`。
- `pnpm run test:a11y` → **4 passed**：`/` `/story` `/geoai` `/p/a11ysmoke01`
  全部 critical=0 serious=0 moderate=0 minor=0，`/p/` **deep-tabs=4**（≥3 硬
  断言）；对比度前后计数：深层扫描暴露 serious×2 → 修复后 color-contrast=0
  （**100% 收敛 ≥50%**；moderate 基线前后均为 0 —— 空对象保持，只减不增）。
- `pytest tests/unit/api_contract/test_field_contract.py --no-cov -q`
  （快照再生成后无 env 复跑）→ 1 passed；`git diff` 快照 **+20 行纯加性**。
- `ruff check app/ tests/ main.py manage.py` → 退出码 0。
- `pnpm run test:ci --maxWorkers=2` → 连续两遍通过（见下方终验输出摘要）。
- `pnpm run build` → 终验一次通过（exit 0）。
- 回归：`pytest tests/jobs/test_job_redaction_progress.py --no-cov -q` →
  21 passed（redaction 白名单面 + 存量脱敏面零回归）；nightly full mock
  既有失败的面（j7/j30 等）与本目标零交集（stash A/B 取证，见 BASELINE.md）。
- 纪律：本地并行度 ≤2（Playwright --workers=1、vitest --maxWorkers=2）；
  build 仅终验一次；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：只读对抗 review subagent（独立于实现者；逐文件 diff + 实测探针）。
- 结论与逐条清偿：见 `planning/GOAL-20261206-P3-ATLAS-PUBLICATION-WORKBENCH-V2/REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：**全加性**——REST 白名单 +3 键（includeIndex/grid_edits/
  corridor_sheeting）、响应 `grid_summary` +`mode`/`total_length_m`
  （旧消费端按缺省 grid 解释）、详情 artifacts +index_map（None=未导出）、
  job result_summary +index_map_source（JobView 不投影该键）、QA 报告
  +disabled_sheet_count（None=不适用）、契约快照 +2 端点块、atlasGrid.json
  只加键、`GridSheet` +2 字段（序列化多两键，消费面全为 `.get`/属性读取）、
  `_grid_sheet_pages` 纸张回退走廊块（无走廊块时行为逐字节不变）。既有
  测试 101 例零回归。
- 回滚：revert 本 PR 单 commit 即回 ADR-0327 形态（无 env 开关、无迁移、
  无数据面变更——`result_summary` 快照键旧代码不读，滞留无害）。
- 残余风险：①real 车道 nightly 红（j1/g48）未在本环境修复（无 docker）——
  修复单在 BASELINE.md，归 chat/georeferencing 面（P4）；②j30/j7 既有缺陷
  修复面在 messages.ts/chat（P4 禁改）；③走廊多排带（宽度超横向幅面）不在
  域内（typed 拒绝指引改参）。

## Out of Scope

- 不改 `.github/workflows/**`（nightly 工作流调整建议——j61 worker 隔离——
  交 P1，见 BASELINE.md）；不改 `frontend/lib/i18n/messages.ts` /
  `components/chat/**`（P4；j30 缺键修复单已交付）；不做交互式拖拽绘制
  新图幅、不做服务端 headless MapLibre；不改网格算法核心切分语义
  （ADR-0323 纯函数零改动）；CHANGELOG.md 归 P1（条目草稿见下）。
- **CHANGELOG 条目草稿**（归 P1 汇入）：
  `feat(atlas): 图集出版工作台 v2——REST 放行 includeIndex/grid_edits/corridor_sheeting，交互式分幅编辑（合并/拆分/重命名/禁用），走廊分幅（strip map，测地里程+方位角整饰），索引图独立导出（PNG/SVG/PDF+血缘）；QA 门 6 升级为启用格数口径；a11y 深层 tab 扫描 + reader 对比度主题修复；i18n 动态键棘轮（ADR-0330）`
