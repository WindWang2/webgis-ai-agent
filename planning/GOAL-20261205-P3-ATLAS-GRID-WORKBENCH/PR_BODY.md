# PR: feat(atlas): p3 图集网格分幅工作台——REST 白名单放行 + 前端表单 / 网格预览 / 提交 / 结果面板（ADR-0327）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261205-P3 任务书（增加功能 for 制图 / WebGIS，`/goal-loop`，基线 `origin/master fdb208fb4` 2026-12-05）；前置 = GOAL-20261204-P2 网格分幅（#2355 已合并，ADR-0323）；决策记录 `docs/adr/0327-atlas-grid-workbench.md`。
- Baseline：`origin/master @ fdb208fb4`（2026-12-05，#2354 合并点；开局 `git fetch` 实测与任务书快照**无漂移**）。
- Dedup：open PR 检查时为 **0**（`gh pr list --state open`）；12-05 并行波占用面核对见 `planning/GOAL-20261205-P3-ATLAS-GRID-WORKBENCH/DEDUP_MATRIX.md`——P1 占 `app/api/**`（atlas_jobs 除外）/migrations/CHANGELOG/api_contract 派生文件，本目标只改 `atlas_jobs.py`；P2 占 `frontend/**`（atlas 除外）；P4/P5 占 chat/tools/extensions，零交集。ADR-0327 空闲实测（现最高 0326）。

## 根因与证据（Problem Evidence）

1. 网格分幅（ADR-0323）仅有 Agent 工具一个入口：`app/api/routes/atlas_jobs.py` `_ALLOWED_POLICY_KEYS`（原 :63）不含 `grid_sheeting`——REST 传 grid 键 = typed 400 诚实拒绝（P2 PR_BODY :22,55,60 明示「REST/UI 入口为后续候选」）。
2. 前端零 UI：master 上 `frontend/` 中 `grid_sheeting|gridSheeting` 无命中（开局 `rg` 实测）；`frontend/components/atlas/` 目录不存在。非 Agent 用户无法按比例尺分幅出图（「已建未接」的可验证事实）。
3. `AtlasJobSpec.validate_semantics`（app/lib/cartography/atlas_job_spec.py:66-74）与 planner 的 grid 路径（app/services/atlas_batch/planner.py:264-296）已就绪——放行只差入口接线，无算法改动（`app/services/atlas_batch/**` 本 PR 零 diff）。

## 改动清单（Architecture & Files）

- **WP1 REST**（`app/api/routes/atlas_jobs.py` 单文件，ADR-0327 D1/D2）：
  - `_ALLOWED_POLICY_KEYS` 增加 `grid_sheeting`（snake_case，与 AtlasPolicy 字段/agent 工具参数单一词表，不设 camelCase 别名）；
  - `_grid_sheeting_from_request`：`GridSheetingRequest.model_validate` typed 校验（非对象/未知键/值域越界/边距吃光幅面 → 400 `grid_sheeting_invalid`），合法 → `model_dump()` 归一化进 policy；
  - 几何拒绝码（`grid_crosses_antimeridian`/`grid_polar_unsupported`/`grid_extent_invalid`/`grid_too_many_sheets` 附建议比例尺）由 dry-run 规划沿既有 `MapSpecSchemaError → 400` 透传——REST 与 agent 工具同一拒绝面；
  - 提交响应加性回显 `grid_summary`（rows/cols/sheet_count/projection/scale；dry-run 成功后重放纯函数取摘要，非网格提交恒 None）；
  - 新只读端点 `POST /api/v1/atlas/jobs/preview-grid`：响应含逐幅 `sheet_id/row/col/scale/bounds_wgs84/neighbors`（前端叠加层直接消费；投影数学不进浏览器——TS 镜像只在临界行列与叠加几何上发散，见 ADR-0327 D2）；无会话数据访问 → 不挂属主守卫（提交面守卫不变）；属主 401/404、幂等语义零变化。
- **WP2 前端**（新目录 `frontend/components/atlas/`，零新依赖）：
  - `lib/api/atlas-jobs.ts` 加性类型与 `previewAtlasGrid`（请求/响应形状对齐 REST 契约，无 `: any`）；
  - `grid-sheeting-form.tsx`：bbox 手填/取当前视图（hud viewport.bounds）+ 比例尺/页面尺寸/边距/重叠率枚举，300ms 防抖预览（rows×cols·图幅数，AbortController 竞态守卫），本地 bbox 即时原因码（镜像码表非投影），提交走既有 `submitAtlasJob`；
  - `grid-preview-layer.ts`：预览图幅 → GeoJSON Polygon FC，经既有 `add_layer`/`remove_layer` 命令通道叠加线图层（map-kit renderer 入口 + custom-overlay 台账，basemap 切换存活；图层 id `atlas-grid-preview`，开关/卸载对称清理）；
  - `grid-sheets-result.tsx`：图幅列表（id/页码/四向邻接，`grid-sheet-model.ts` 确定性重建）+ 任务中心链接（不伪造产物 URL——渲染在 durable job 异步完成）；
  - a11y：label+`aria-describedby` 错误提示、叠加开关 `aria-pressed`、全键盘可达（vitest 锁 Space 切换）；
  - 挂载 = 地图工作台制图排版 tab 新 `StudioSection`（`map-studio-tab.tsx` import + 2 行 JSX；**既有图集批次表单与提交路径零改动**）。
- **WP3 旅程与文档**：
  - i18n：`frontend/messages/{zh-CN,en-US}/atlasGrid.json`（同键集；原因码键走静态 `ERROR_KEYS` 映射，无模板串拼接）；`frontend/lib/i18n/messages.ts` 一次命名空间注册（既有五点模式，净增 5 行）；
  - `frontend/e2e/journeys/j63-atlas-grid.journey.ts`（mock 档：历史抽屉选 s-j1 → 制图 tab → 填表 → 预览 2×3·6 幅 → 提交 → 结果面板 ≥4 图幅 + 提交体断言 + 截图）；`e2e/helpers/registry.ts` **末尾追加 1 行**；
  - `docs/adr/0327-atlas-grid-workbench.md`（Status: 已实现）；`docs/user-guide/atlas-grid-sheeting.md` 更新为三入口（UI/REST/agent）+ 边界披露（REST `includeIndex` 未放行）。
- **契约加性刷新**：`tests/quality/snapshots/api_contract_fields.json`（+1 字段行 +1 新端点块）、`docs/api-docs.md` 目录区（+1 行）——`API_CONTRACT_FIELDS_UPDATE=1` 与 `scripts/gen_api_docs.py` 再生成，diff 纯加性。
- 新增：`frontend/components/atlas/{grid-sheeting-form,grid-sheets-result}.tsx`、`{grid-preview-layer,grid-sheet-model}.ts`（+2 测试文件）、`tests/unit/atlas_batch/{conftest.py,test_atlas_jobs_grid.py}`、`frontend/messages/*/atlasGrid.json`、`frontend/e2e/journeys/j63-atlas-grid.journey.ts`、`docs/adr/0327-atlas-grid-workbench.md`、`planning/GOAL-20261205-P3-ATLAS-GRID-WORKBENCH/`。
- 修改：`app/api/routes/atlas_jobs.py`、`frontend/lib/api/atlas-jobs.ts`、`frontend/lib/i18n/messages.ts`（5 行注册）、`frontend/components/sidebar/map-studio-tab.tsx`（import+2 行）、`frontend/e2e/helpers/registry.ts`（1 行）、`tests/quality/snapshots/api_contract_fields.json`、`docs/api-docs.md`（1 行）、`docs/user-guide/atlas-grid-sheeting.md`、`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py`（**1 行**：删未用 `import os`，见 Review 节）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q` → **101 passed**（92 既有全绿 + 新增 9：提交面 7 + 预览面 2；用例名见 `tests/unit/atlas_batch/test_atlas_jobs_grid.py`——`test_grid_submit_success_echoes_grid_summary` / `test_grid_unknown_key_typed_400` / `test_grid_crosses_antimeridian_typed_400` / `test_grid_too_many_sheets_400_with_suggested_scale` / `test_grid_page_budget_cap_rejects` / `test_grid_unowned_session_404` / `test_grid_without_grid_still_zero_change` / `test_grid_preview_returns_sheets_for_overlay` / `test_grid_preview_typed_rejections`）。
- `cd frontend && pnpm run typecheck` → 退出码 0；`pnpm run lint` → 0 警告；`pnpm vitest run test/i18n/key-completeness.test.ts` → 10 passed；`rg -n ": any" frontend/components/atlas frontend/lib/api/atlas-jobs.ts` → 0 命中。
- `pnpm vitest run components/atlas components/sidebar/map-studio-tab.test.tsx` → 23 passed（新增 11 + 挂载点回归 12）。
- `pnpm vitest run tests/e2e-lanes/changed-lanes.test.ts` → 19 passed（journey disk ⊆ registry 双向门禁）。
- `pnpm exec playwright test e2e/journeys/j63-atlas-grid.journey.ts --project=journeys --workers=1` → **1 passed (7.5s)**（清偿后串行复跑）；截图 `docs/assets/adr-0327-grid-workbench.png`。
- `pytest tests/unit/api_contract -q --ignore=tests/unit/api_contract/test_schemathesis.py --no-cov` → 61 passed / 1 failed（`test_response_model_coverage`：22 个缺 response_model 端点 = master `fdb208fb4` **既有债务**，P1 波认领；干净 master 独立 worktree 复核同败；本目标 `preview-grid` **不在**清单内）。
- `pytest tests/test_api_docs_drift.py --no-cov -q` → 3 passed（生成区已再生成）。
- `ruff check app/ tests/ main.py manage.py` → 退出码 0（CI pin ruff==0.16.8 与本地 0.17.6 双版本验证；0.16.8 经临时 venv `/tmp/venv-ruff0168`）。
- `git diff --name-only origin/master...HEAD` 不含 frontend/package.json、pnpm-lock.yaml、playwright.config.ts、eslint.config.mjs、app/services/atlas_batch/**、CHANGELOG.md、.github/workflows/**、app/services/chat/**；`git diff --check origin/master` 通过。
- `pnpm run test:ci --maxWorkers=2` 终态连续两遍通过（766 files / 7128 passed + 1 expected fail；另有一次 pass1 失败为 `components/data-import/import-workbench.test.tsx` 既有 flaky——断言 mock 恰好调用 2 次的时序敏感用例，与本目标零交集，隔离复跑 3×13 passed、其后两遍连续全绿）；`pnpm run build` 终验一次通过（exit=0）。
- 纪律：本地串行/并行度 ≤2；build 仅终验一次；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：只读对抗 review subagent（独立于实现者；逐文件 diff + 实测探针：pytest 复跑 / ruff / vitest / `plan_grid_sheets` 1.29ms 实测 / 模块双加载探测 / GRID_REQUEST 数值稳定性分析）；结论：**ACCEPT-after-fixes（清偿后接受）**。
- 计数：**P0 ×0 / P1 ×1 / P2 ×6**；逐条清偿（详见 `planning/.../REVIEW.md`）：
  - `P1-1 前端原因码读取了 legacy 信封字段`（生产统一信封 `data.code`，原读 `detail.code` 致映射全死、locale 失效）→ `gridErrorCode` 主读 `body.data.code` + legacy 兜底；vitest fixture 改生产契约；ADR-0327 D5 同步。覆盖：fixture 即生产信封，映射测试全绿。
  - `P2-1 本地 bbox 预检码序与后端不一致`（S≥N 误映射跨线码）→ `gridBboxIssue` 重排为后端 `_validate_extent` 同序 + vitest 补 S≥N 断言。
  - `P2-2 截图未入库` → j63 串行重跑（1 passed）产出 `docs/assets/adr-0327-grid-workbench.png` 随 PR 提交。
  - `P2-3 陈旧 __pycache__` → 清理。`P2-4 无关清理混入` → 维持 + 越界披露（见下）。`P2-5 ERROR_KEYS 缺 2 码` → 补 `atlas_grid_conflicts_print_layout`/`atlas_policy_invalid`（zh/en 同键集）。`P2-6 pageBudget×grid 帽覆盖缺口` → 新增 REST 用例 `test_grid_page_budget_cap_rejects`（pageBudget=3 + 6 幅 → typed 拒绝附建议比例尺）。
  - Review 确认通过：`max_sheets` 口径恒等、preview-grid 无鉴权合理（纯函数 1.29ms、输入全有界、无会话访问）、conftest 无模块双加载、GRID_REQUEST 数值稳定（距 ceil 边界 21%/13%）、页码推导与后端 `idx+1` 口径逐例一致、模型镜像逐字符一致、i18n 双语逐键一致、契约纯加性、边界零违规。
- 既有越界披露：`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py` 删 1 行未用 `import os`（F401，#2357 合入的 master lint 债务；无并行波次认领该文件；验收门要求 ruff 退出码 0；改后该文件 12 passed 无回归）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：REST/响应/契约全部**加性**——`grid_summary` 缺省 None、`preview-grid` 新路径、既有 7 键白名单行为与 400 码不变；UI 为新独立 `StudioSection`，既有图集批次提交路径零 diff；`AtlasPolicy`/planner/executor/QA 未触碰（`app/services/atlas_batch/**` 零改动）。
- 预览端点无鉴权（ADR-0327 D2）：纯几何计算、输入全有界（`GridSheetingRequest` 闭合词表）、无会话/数据访问、毫秒级——无属主面与滥用面。
- 回滚：revert 单 commit 全量回退（无 env 开关——入口为显式 opt-in 请求，缺省路径不可达）。
- 残余风险：经 REST/UI 暂不可请求索引页（`includeIndex` 未放行，agent 工具/Python API 仍可；指南与 ADR 已披露）；预览与提交预算帽口径差（预览 20 / 提交 min(pageBudget,20)）——UI 固定 pageBudget=20 故两口径一致。

## Out of Scope

- 交互式拖拽分幅编辑、走廊分幅 / strip map、服务端 headless MapLibre（ADR-0323/0327 边界沿用）。
- 提交后轮询 UI（任务中心既有能力）；REST `includeIndex` 放行（后续候选）。
- CHANGELOG.md / README / `.goal-loop-ledger.md`（P1/P2 波所有）。
- `app/services/atlas_batch/**` 网格算法与 QA 门（只读消费，零 diff）。

<!-- 字段核对：来源✓ Baseline✓ Dedup✓ 根因证据✓ 改动清单✓ 验证命令✓ Review✓ 风险回滚✓ OutOfScope✓ -->
