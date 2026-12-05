# BASELINE — GOAL-20261205-P3 图集网格分幅工作台

- 基线：origin/master `fdb208fb4`（2026-12-05，#2354 合并点），与目标书「已核对事实」一致，开局 `git fetch` 后 master 未前移。
- worktree：`../wt-20261205-p3`，分支 `zcode/p3-atlas-grid-workbench-20261205-fdb208fb`（跟踪 origin/master）。
- 前端依赖：`pnpm install --frozen-lockfile` 成功（exit 0）。后端复用主仓 venv。

## 开局三读结论（2026-12-05 实测）

1. **master 日志**：`fdb208fb4`（#2354 support-transform 合并）为最新 first-parent；#2355（P2 网格分幅）、#2356（P1 基线绿）、#2357（P3 workflow editor）、#2358/#2359（P4/P5）均已入基线。
2. **open PR**：`gh pr list --state open` → **0 个**。无派生文件重叠需要处理；12-05 P1 波（22 个缺 response_model 清单）若后续开放，rebase 时刷新契约快照（执行协议第 7 步已含）。
3. **相关代码现状（关键事实）**：
   - `app/api/routes/atlas_jobs.py:63` `_ALLOWED_POLICY_KEYS`（7 键 camelCase）；`:79` 未知键 → 400 `atlas_policy_invalid`；`:150` 与 `:173` 两处 MapSpecSchemaError → typed 400（code 透传）；非本人项目走 `verify_session_owner`（`:132`）。
   - `app/services/atlas_batch/grid_sheeting.py`：`GridSheetingRequest`（闭合词表 extra=forbid、bbox/target_scale/page_*_mm/margin_mm/overlap_ratio 全有界）、`plan_grid_sheets(request, *, max_sheets)` 纯函数（<1ms）、拒绝码 `grid_crosses_antimeridian`/`grid_extent_invalid`/`grid_polar_unsupported`/`grid_too_many_sheets`（message 附建议比例尺）、披露 `grid_single_sheet`。
   - `app/lib/cartography/publication_ir.py`：`AtlasPolicy.grid_sheeting: Optional[Dict]`（与 include_index 同级）；planner 在 grid 在场时 `plan_grid_sheets(max_sheets=min(page_budget, MAX_ATLAS_PAGES))` 后传入 `plan_publication_pages(grid_sheets=...)`。
   - `app/services/atlas_batch/submit.py:65` `dry_run_plan` → `{page_count, cover, first_page_id, last_page_id, degradations}`（无 grid 键）——grid 拒绝码经 planner 的 plan_grid_sheets 自然冒泡（MapSpecSchemaError）。
   - 前端：图集面板在 `frontend/components/sidebar/map-studio-tab.tsx`（layout SubTab 内 vector-pdf 分支的 atlas 表单 + `handleAtlasBatchSubmit` 调 `submitAtlasJob`）；API 客户端 `frontend/lib/api/atlas-jobs.ts`（`AtlasPolicyRequest` camelCase、无 grid 字段）。`frontend/components/atlas/` 目录不存在（本目标新建）。
   - REST 测试、map-kit GeoJSON 图层入口、e2e j62/registry、i18n 注册方式：见开局 subagent 审计报告（REVIEW.md 引用）。
   - ADR 编号：现最高 0326，本目标取 **0327**。
   - 用户指南：`docs/user-guide/atlas-grid-sheeting.md` 已存在（P2 产物，本波补「网格分幅工作台」小节而非新建页）。

## 与并行波次的占用面核对

- P1（基线绿/docs truth）：占 `app/api/**` 中 atlas_jobs **以外**文件、`migrations/**`、`CHANGELOG.md`、`tests/unit/api_contract/**` 派生文件——本目标只改 `atlas_jobs.py`，契约快照按加性刷新。
- P2（本波补账）：占 `frontend/**` 中 atlas 以外、`.github/workflows/**`、`.goal-loop-ledger.md`——本目标不碰。
- P4/P5：占 `app/services/chat/**`、`app/tools/**`、`app/extensions/**`——本目标零交集。
- ADR 0328/0329 归 P4/P5；若冲突在 DEDUP_MATRIX 记录顺延。
