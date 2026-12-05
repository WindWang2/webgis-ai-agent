# DEDUP_MATRIX — GOAL-20261204-P2 与并行波次去重

| 占用方 | 占用文件/面 | 本目标交集 | 处置 |
|---|---|---|---|
| PR #2354（support-transform） | 39 文件：app/main.py、app/lib/gis/algorithms/interpolation.py、app/lib/gis/method_references.py、app/api/routes/support_transform.py、app/lib/geo_analysis/support_transform.py、app/services/support_transform/**、app/tools/__init__.py、app/tools/support_transform_tools.py、docs/api-docs.md、docs/dev/endpoint-scope-matrix.csv、docs/science/ALGORITHM_CATALOG.md、docs/features/support-transform.md、frontend/**（page.tsx、messages.ts、supportTransform.json、components/support-transform/**、lib/api/support-transform.ts）、scripts/generate_endpoint_scope_matrix.py、tests/quality/snapshots/*、tests/unit/support_transform/*、planning/GOAL-20261128-02-** | **零交集**（本目标不改 app/tools/__init__.py；新文件 app/services/atlas_batch/grid_sheeting.py、改动 atlas_batch 5 文件 + publication_ir.py + atlas_export_tools.py + 文档） | 无冲突 |
| P1（baseline-gates） | CHANGELOG.md、README.md、docs/adr/ 既有文件 | 本目标不改 CHANGELOG/README；ADR-0323 是**新文件**（0320–0323 实测空闲，现最高 0319）；引用 #2348 ADR 时写文件路径 `docs/adr/0317-publication-hillshade-embed-and-atlas-index-page.md` 不写编号 | 无冲突 |
| P3（workflow orchestrator 后续） | workflow_runtime、frontend/components/workflow/** | 零交集 | 无冲突 |
| P4/P5 | Pi 相关文件 | 零交集 | 无冲突 |
| #2348 既有能力 | 索引页/_render_index_svg/render_inset_locator/PUBLICATION_HILLSHADE_EMBED | **复用不重造**：缩略生产者 `render_inset_locator` 直接复用；索引页预算闸口径复刻；publication_export.py 不改 | 复用 |
| G34 print_layout_authoring | pages.py 分页算法 | 只读消费（回归对拍），不改 | 边界遵守 |
| REST 提交路由 | app/api/routes/atlas_jobs.py 白名单 | 不改（验收禁区）；REST 本波不承载 grid 键（DECISIONS D5） | 后续候选 |

## 编号占用

- ADR-0323：新增占用（2026-12-04 实测 0320–0323 全空闲）。
- 披露/拒绝码新词表：`grid_crosses_antimeridian`、`grid_polar_unsupported`、`grid_extent_invalid`、`grid_too_many_sheets`、`grid_single_sheet`（披露非拒绝）、`grid_sheeting_requires_plan`、`atlas_local_requires_grid_shared`、QA 违规码 `grid_sheet_count_mismatch`、`grid_coverage_insufficient`、`grid_annotation_mismatch`。与 `render_diagnostics.py` 既有码无冲突（grep 实测无 grid_ 前缀码）。
