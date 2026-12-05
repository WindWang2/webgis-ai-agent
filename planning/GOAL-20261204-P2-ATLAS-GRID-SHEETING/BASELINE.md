# BASELINE — GOAL-20261204-P2 图集网格分幅

- 基线：origin/master `d73b0d47d`（2026-12-04，PR #2353 合并点），与目标书「已核对事实」一致，master 未前移。
- worktree：`../wt-20261204-p2`，分支 `zcode/p2-atlas-grid-sheeting-20261204-d73b0d47`。
- venv：复用主仓 `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（pyproj/pydantic/pytest/weasyprint 齐全，无 editable 安装）。

## 开局三读结论（2026-12-04 实测）

1. **master 日志**：`d73b0d47d`（#2353 typography-review-closeout）为最新 first-parent；#2348（P3 hillshade+atlas index）已在基线内。
2. **open PR**：仅 #2354（support-transform，39 文件）。占用面与目标书一致：`app/main.py`、`app/lib/gis/algorithms/interpolation.py`、`app/lib/gis/method_references.py`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`、`docs/science/ALGORITHM_CATALOG.md`、`frontend/app/page.tsx`、`frontend/lib/i18n/messages.ts`、`frontend/messages/*/supportTransform.json`、`scripts/generate_endpoint_scope_matrix.py`、`tests/quality/snapshots/*`、`tests/unit/support_transform/*`、`app/api/routes/support_transform.py`、`app/lib/geo_analysis/support_transform.py`、`app/services/support_transform/**`、`app/tools/__init__.py`、`app/tools/support_transform_tools.py`、`frontend/components/support-transform/**`、`frontend/lib/api/support-transform.ts`、`planning/GOAL-20261128-02-SPATIAL-SUPPORT-SCALE/**`。**本目标零交集**（注意：`app/tools/__init__.py` 属 #2354，本目标不改它）。
3. **相关代码现状**：
   - `atlas_batch`：planner（327 行，100% 复用 `plan_publication_pages`）、executor（616 行，渲染→QA 门 1–5→组装→manifest）、page_compiler（142 行，页头注入，索引页豁免）、qa（222 行，5 门）、manifest（`_MAX_PAGES=22`）、submit（dry-run 规划）、tasks。
   - `AtlasPolicy`（publication_ir.py:76）：drivers = frames/category/feature/time/product；`include_index: bool`（索引页请求块所在）；frozen + extra=forbid。
   - `plan_publication_pages`（publication_ir.py:455）：页去重 → G34 纸张覆写 → 封面 → 索引页插入（成员 ≥3）→ 编号 → component_ir。
   - 索引页渲染：`publication_export._render_index_svg`（:1149），缩略图生产者 = `svg_marginalia.render_inset_locator`（:689）。
   - 视口裁剪：`compile_publication_page` 以 `bounds=page.bounds` 传给 SVG 编译器（:325）——网格页只需 bounds 即得裁剪。
   - `print_layout_authoring/pages.py:1-5` 明示 G34 不新增网格分幅算法（本目标不动 pages.py）。
   - REST 提交路由 `app/api/routes/atlas_jobs.py:63` `_ALLOWED_POLICY_KEYS` 封闭白名单（**验收禁止改 app/api/****，REST 面本波不承载 grid 键，见 DECISIONS D5）。
   - ADR 编号：0320–0323 空闲（现最高 0319），取 **0323**；ADR-0317 撞号（publication-hillshade vs workflow-orchestrator）已被 P1 重编号波次认领，本目标只引用文件路径。
   - 用户指南：`docs/user-guide/` 无图集页（仅 map-comparison），故 WP4 新增图集网格分幅指南页。
