# REVIEW — GOAL-20261205-P3 独立对抗审计

- Reviewer：只读对抗 review subagent（general-purpose，独立于实现者；逐文件
  `git diff origin/master` + 未跟踪新增全量 + 实测探针：pytest 100 passed
  复跑、ruff、vitest、`plan_grid_sheets` 1.29ms/次实测、模块双加载探测、
  GRID_REQUEST 数值稳定性分析）。
- 结论：**ACCEPT-after-fixes**（清偿后接受）。
- 计数：**P0 ×0 / P1 ×1 / P2 ×6**。

## P1 清偿

| # | 问题 | 证据 | 清偿 |
|---|---|---|---|
| P1-1 | 前端 `gridErrorCode` 读 `body.detail.code`，生产统一信封把 dict detail 放 `data`（`app/core/exception.py:282-284,299`；transport 不发 legacy `x-error-envelope` 头）→ ERROR_KEYS 映射全死、locale 失效 | `frontend/lib/api/model-authoring.ts:6,176` 既有惯例同读 `data.code`；本 changeset 的 REST 测试自证 `data.code` | `gridErrorCode` 改主读 `body.data.code` + legacy `detail.code` 兜底（`grid-sheeting-form.tsx`）；vitest fixture 改生产信封形状；ADR-0327 D5 措辞同步。覆盖：`apiError()` fixture 即生产契约，原因码映射测试全绿 |

## P2 清偿

| # | 问题 | 清偿 |
|---|---|---|
| P2-1 | 本地 bbox 预检码序与后端不一致（S≥N 误映射跨线码；\|lat\|>90 误映射极区码） | `gridBboxIssue` 重排为后端 `_validate_extent` 同序（值域→W≥E→跨度→S≥N→极区）；vitest 补 S≥N → extent 文案断言 |
| P2-2 | j63 截图未入库 | 串行重跑 j63（1 passed 7.5s）产出 `docs/assets/adr-0327-grid-workbench.png`（148KB），随 PR 提交；PR body 引用 |
| P2-3 | 陈旧 `tests/unit/atlas_batch/__pycache__/`（已删 `__init__.py` 的残留） | `rm -rf` 清理（已 gitignore，纯卫生） |
| P2-4 | 无关清理混入（workflow_runtime 删未用 import） | 维持并已在 PR body / LEDGER 披露越界理由（master 既有 F401 债务 + ruff 验收门） |
| P2-5 | ERROR_KEYS 缺 `atlas_grid_conflicts_print_layout` / `atlas_policy_invalid` | 两键补入映射表 + zh/en JSON（同键集，key-completeness 守门） |
| P2-6 | REST 未覆盖 pageBudget×grid 硬帽交互 | 新增 `test_grid_page_budget_cap_rejects`（pageBudget=3 + 6 幅 → `grid_too_many_sheets` 附建议比例尺）；REST 用例 8→9 |

## Review 确认通过的关键项（摘要）

- `max_sheets` 口径恒等（路由 `min(page_budget or 20, 20)` ≡ planner
  `min(spec.atlas.page_budget, MAX_ATLAS_PAGES)`；`or 20` 为死分支）；
- preview-grid 无鉴权合理（无会话/数据访问、输入全有界、1.29ms/次）、
  路由无匹配歧义、异常映射完备（ValidationError / MapSpecSchemaError 两面）；
- conftest 跨包 import 无模块双加载（两种收集顺序实测单模块名）；
- GRID_REQUEST 数值稳定（ceil 比值距整数边界 21%/13%，pyproj 漂移不可翻转；
  另有 1e-9 eps 守卫）；
- 页码推导与后端 `idx+1` 统一口径逐例一致（封面/索引偏移、cover=false、
  索引页余量推导）；模型镜像与后端 `_sheet_id`/`expected_neighbors` 逐字符
  一致（含越界行为镜像）；
- i18n zh/en 键集与占位符逐键一致，组件字面量键与 ERROR_KEYS 全部存在；
- j63 与 installJourneyStubs 无路由冲突（无 atlas stub），选择器鲁棒；
- 契约快照纯加性（端点总数 912→913 同步）；边界清单零违规；
- 性能：防抖/abort 竞态正确、叠加 add/remove 严格配对、双跑 ≈2.6ms 可忽略。

## 清偿后验证（2026-12-05 实测）

- `pytest tests/unit/atlas_batch --no-cov -q` → 9 passed；ruff（0.16.8）→ 0
- `pnpm vitest run components/atlas test/i18n/key-completeness.test.ts` → 21 passed
- `pnpm run typecheck` / `pnpm run lint` → 退出码 0
- `pnpm exec playwright test e2e/journeys/j63-atlas-grid.journey.ts --project=journeys --workers=1` → 1 passed（7.5s，截图产出）
- 终态 `pnpm run test:ci --maxWorkers=2` ×2 与 `pnpm run build` → 见 LEDGER R8
