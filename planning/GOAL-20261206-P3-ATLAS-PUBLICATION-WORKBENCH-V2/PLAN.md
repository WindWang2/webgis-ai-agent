# PLAN — GOAL-20261206-P3 图集出版工作台 v2

7 个 WP，依赖序：WP1（独立）∥ WP2 后端 → WP3 后端 → WP4（依赖 2/3 的计划模型）→ 前端（WP2/3/4 的 UI 面）→ WP5/WP6（并行线）→ WP7 文档 → 终验 → review → PR。

## 轮次规划（goal-loop；每轮单一改动 + 亲自验证 + LEDGER 记账）

| 轮 | 改动 | 验证 |
|---|---|---|
| R1 | WP1 `_ALLOWED_POLICY_KEYS` + `includeIndex`（bool 严格校验 + policy 映射 `include_index`）+ REST 测试 ≥2 | `pytest tests/unit/atlas_batch tests/cartography/atlas_batch -q` |
| R2 | WP2 `edit_grid_plan` 纯函数（merge/split/rename/disable + 拒绝码）+ 计划模型扩展（`disabled` 字段 + 编辑后邻接复算）+ QA 门 6 适配 + 测试 ≥6 | 同上 + QA 门三编辑计划断言 |
| R3 | WP3 `corridor_sheeting.py`（等里程切分 + 方位角 + 三拒绝码 + 与 grid 互斥 `atlas_sheeting_conflict`）+ planner 接入 + 页编译方位角标注 + 测试 ≥8 | 同上 |
| R4 | WP4 `export_index_map`（preview-grid 旁新端点或结果路由加性动作；PNG/SVG/PDF；publication_export 组装；血缘进 generated_files atlas 适配器）+ 测试 ≥3 | pytest + PDF XObject 探针 |
| R5 | 前端：`grid-sheet-model.ts` 编辑操作 TS 镜像 + `grid-preview-layer`/结果面板交互（选中/合并/拆分/重命名/禁用，键盘可达）+ 提交载荷编辑计划 + vitest ≥8 | `pnpm vitest run components/atlas` |
| R6 | 前端：导出索引图按钮（三格式）+ i18n atlasGrid 新键 + vitest | 同上 |
| R7 | e2e：j63 扩展「编辑→提交」+ j65 走廊旅程 + registry 1 行 | `playwright test j63 j65 --workers=1` |
| R8 | WP5 nightly 本地复现 + 分诊（real j1/g48、full mock）→ 修复或 BASELINE.md 修复单 | 本地复跑证据 |
| R9 | WP6-1 对比度 moderate 基线 + 主题层收敛 ≥50% | `pnpm run test:a11y` 前后计数 |
| R10 | WP6-2/3 i18n 动态键扫描 + /p/[code] 深层 a11y tab ≥3 | vitest + test:a11y |
| R11 | WP7 ADR-0330 + 用户指南 + UBIQUITOUS_LANGUAGE | 文档核对 |
| R12 | 终验：全部验收命令 ×2（关键项）+ 契约快照 + 边界 diff 检查 | 见任务书清单 |
| R13 | 独立 review（subagent #3）+ 清偿 + LEDGER 结 + PR | `gh pr create` |

## 关键设计预决（待 subagent 审计校准后修订进 DECISIONS）

1. **编辑后计划的 QA 兼容**：`GridSheetingPlan` 加性扩展（`disabled` 标志位 + 编辑历史披露），verify_sheet_grid 的「成员页数 == rows×cols」判据改为「== 启用格数」；行列查表保持 (row,col) 唯一（merge 产物占左上格锚点、split 占父格锚点）。
2. **走廊计划同构**：复用 `GridSheet`/`GridSheetingPlan` 模型（row=0 恒定、col=里程序号、neighbors n/s=None、e/w=前后幅），`GridSheetingRequest` 不复用（新 `CorridorSheetingRequest`）；planner 以 `corridor_sheeting` 请求块对称接入；页编译标注加「方位角」行（binding.grid_sheet 加 `bearing_deg`）。
3. **索引图导出**：`POST /api/v1/atlas/jobs/{job_id}/index-map`（fmt ∈ png/svg/pdf）——从 job result_summary 的 grid/计划投影重渲染（`render_grid_index_svg` 同源）+ WeasyPrint（pdf）/rsvg（png）+ `record_export_lineage`（generated_files atlas 适配器读 result_summary.artifacts，故产物名进 artifacts 投影即可入账）。
4. **includeIndex**：camelCase 与既有键一致（任务书明示「与 AtlasPolicy 字段名 include_index 同一词表」指语义，键名按既有 REST camelCase 惯例 → `includeIndex`，映射 policy `include_index`）。

## 边界备忘（越界即不合格）

不改：`frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts`、`frontend/lib/i18n/messages.ts`、`.github/workflows/**`、`tests/quality/**`、`app/services/workflow_runtime/**`、`frontend/components/workflow/**`、`frontend/e2e/journeys/j64-*.ts`、P2 的后端分片测试、Pi 与用量文件。
`frontend/e2e/helpers/registry.ts` 只末尾追加 1 行；`frontend/messages/*/atlasGrid.json` 只加键。
