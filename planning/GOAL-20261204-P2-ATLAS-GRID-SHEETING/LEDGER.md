# LEDGER — GOAL-20261204-P2 图集网格分幅

goal-loop 记账（本目标专属账本；共享 `.goal-loop-ledger.md` 未触碰）。

## 迭代记录

| 轮 | 改动 | 验证 | 结果 |
|---|---|---|---|
| R1 | 开局三读 + worktree `../wt-20261204-p2`（基线 `d73b0d47d` 未前移；open PR 仅 #2354，零交集） | master log / gh pr list / #2354 文件清单 | ✅ 记入 BASELINE |
| R2 | planning 文档落盘（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX） | — | ✅ |
| R3 | WP1 `grid_sheeting.py` 纯函数 | 冒烟：3×2/邻接/确定性/三拒绝码 | ✅ |
| R4 | WP2 schema + planner + page_compiler + qa 门 6 + executor + manifest + 工具 | 冒烟：3×2 规划→门 6 过 | ⚠️ 抓到 falsy-zero bug（`gs.get("row") or -1` 把 row=0 当缺失）→ 修复重验 ✅ |
| R5 | 审计一（数据流）结论落地：P1 page_budget 硬帽（`plan_grid_sheets(max_sheets=)`，拒绝式非截断）；P2 G34 互斥 typed 拒绝；P2 manifest 逐页 grid 投影 | 预算 5 < 6 幅 → `grid_too_many_sheets`；print_layout 冲突 → typed | ✅ DECISIONS D11–D13 |
| R6 | 审计二（几何）P0/P1 落地：经度跨度 ≥180° 拒绝、反投影经线展开、aea 标准纬线拟合、`-0.0` 归一化、lru_cache 移除、带缘披露 | 审计病态用例逐条复验（近 180° 并集覆盖 / zone 61 规避 / 宽带 aea / 符号位负零） | ✅ DECISIONS D8/D9 修订 |
| R7 | WP3 `test_grid_sheeting.py`（8 用例） | 首跑 7 过 1 挂（大范围用例触发预算拒绝）→ 调参复跑 | ✅ 8/8 |
| R8 | WP3 `test_grid_atlas_batch.py`（6 用例） | 首跑 4 过 2 挂（stub 缺属性 / 页数断言含索引页）→ 修复复跑 | ✅ 6/6 |
| R9 | WP4 ADR-0323 + PARITY 行 + 用户指南 + 回执链补注 | — | ✅ |
| R10 | ruff 全仓 | `ruff check app/ tests/ main.py manage.py` | ✅ exit 0（2 处 F401 autofix） |
| R11 | 3×2 端到端导出产物 | 8 页（cover+index+A-01..B-03）、6 门全过、PDF 230KB + manifest 落 `artifacts/` | ✅ |
| R12 | 新增子集连续两遍 | `test_grid_sheeting.py + test_grid_atlas_batch.py` 14 用例 ×2 | ✅ 两遍全绿 |
| R13 | tests/cartography 全量回归 | 4420 passed / 8 failed——**8 失败全部在干净 master（`../wt-baseline-check` @ `d73b0d47d`）同口径复现 → 零新增失败**；`test_tool_meta_contract` 2 失败同经基线复现 | ✅ |
| R14 | 独立对抗 review（只读 subagent #3，实测探针 4 轮 + 回归 3 批） | **0 P0 / 0 P1 / 4 P2** | ✅ ACCEPT |
| R15 | P2 ×4 + 微瑕 ×2 清偿（采样措辞如实化 / 空 sheets fail-closed / 指南入口时序 / lib 对称守卫 `grid_sheeting_requires_request`） | 新增 2 回归测试；子集 **16/16 连续两遍**；atlas_batch **92/92**；ruff 0 | ✅ |
| R16 | REVIEW.md / PR_BODY 回填落盘 | — | ✅ |
| R17 | rebase origin/master（无漂移 `d73b0d47d`）+ push + `gh pr create`（不合并、不等 CI） | `git diff --check` 通过、禁区清单 0 命中 | ✅ PR 见 PR_BODY/收尾结行 |

## 边界遵守核对

- `CHANGELOG.md` / `README.md` / `docs/api-docs.md` / `docs/adr/` 既有文件 / `.goal-loop-ledger.md`：未改（ADR-0323 为新文件）。
- `app/api/**` / `frontend/**` / `tests/quality/snapshots/*` / `docs/dev/endpoint-scope-matrix.csv`：未改。
- `app/services/print_layout_authoring/pages.py` / `mapspec_to_svg.py` / `mixed_map_export.py` / `publication_export.py`：未改（git diff 核对）。
- #2354 的 39 文件：零交集（含 `app/tools/__init__.py` 未触碰）。
- UBIQUITOUS_LANGUAGE.md：无图集术语（条件「若有图集术语则补」不成立）→ 未改，PR body 披露。

## 收尾结行

2026-12-05 完成。分支 `zcode/p2-atlas-grid-sheeting-20261204-d73b0d47`（基线
`d73b0d47d` 无漂移），改动 = 9 修改 + 6 新增路径（含 ADR-0323、用户指南、
planning 目录与 3×2 端到端产物 `artifacts/grid_3x2_atlas.pdf`）。验收清单全过：
atlas_batch 92/92（新增 16 用例 ≥12，连续两遍全绿）；3×2 → 6 成员页 + 索引页
6 门全过（QA 报告见 `artifacts/grid_3x2_atlas.manifest.json`：`sheet_grid_complete=true`、
`index_page_present=true`、grid 块 rows=2/cols=3/coverage_ok=true）；邻接标注
逐页一致 + 篡改违规 + 超限 `grid_too_many_sheets` + `grid_sheeting=None` 零变化 +
血缘（result_summary.pages → generated_files producers 数据源）测试全过；
ADR-0323 `Status: 已实现`；PARITY/用户指南已更新；ruff 0；回归零新增失败；
三 subagent 审计/对抗清偿完毕（P1 ×1 + P0 ×2 + P2 ×4 全处理）；PR 已创建未合并、
未等 CI。worktree `../wt-20261204-p2` 保留。
