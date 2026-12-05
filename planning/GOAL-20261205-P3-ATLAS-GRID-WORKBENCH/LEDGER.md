# LEDGER — GOAL-20261205-P3 图集网格分幅工作台

格式：`R<n> ｜ 单一改动 ｜ 验证 ｜ 结论`

- R0 ｜ Phase 0 开局 ｜ fetch+worktree+pnpm install(exit 0)+三读+2 只读 subagent 审计 ｜ 基线 `fdb208fb4` 无漂移；open PR=0；planning 落盘 BASELINE/PLAN/DEDUP_MATRIX ｜ 完成
- R1 ｜ WP1 REST：`atlas_jobs.py` 白名单放行 `grid_sheeting` + `GridSheetingRequest` typed 校验（400 `grid_sheeting_invalid`）+ 提交响应加性 `grid_summary` + 新只读端点 `POST /atlas/jobs/preview-grid`（纯几何、无会话访问、同拒绝词表） ｜ `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q` → **100 passed**（92 既有 + 8 新增：提交 6 + 预览 2）；`ruff check app/ tests/ main.py manage.py` 双版本（0.16.8 CI pin / 0.17.6 本地）退出码 0 ｜ 完成
  - 越界记录：`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py` 删 1 行未用 `import os`（F401）——master 既有 lint 债务（#2357 合入），无并行波次认领该文件，验收门要求 ruff 0；改后该文件 12 passed 无回归。
- R2 ｜ WP2 前端：`lib/api/atlas-jobs.ts` 加性类型（`AtlasGridSheetingRequest`/`AtlasGridSummary`/`AtlasGridSheet`/`AtlasGridPreviewResponse` + `grid_summary` 响应字段）+ `previewAtlasGrid`；新目录 `frontend/components/atlas/`（form/result/preview-layer/sheet-model 四文件，零新依赖）；i18n `atlasGrid` 命名空间（zh/en 同键集）+ messages.ts 五点注册；map-studio-tab 挂载（import + 1 个 StudioSection） ｜ `pnpm run typecheck` 退出码 0；`pnpm run lint` 0 警告；key-completeness 10 passed ｜ 完成
- R3 ｜ WP3 vitest：`grid-sheeting-form.test.tsx`（8 用例：跨 180° 即时文案 / 取当前视图 / 防抖预览与请求形状 / 预览原因码映射 / 叠加添加清理 / 键盘 aria-pressed / 提交成功渲染 / 提交原因码）+ `grid-sheets-result.test.tsx`（3 用例） ｜ 11 passed；map-studio-tab 回归 12 passed（合跑 23 passed） ｜ 完成
- R4 ｜ WP3 Playwright：`e2e/journeys/j63-atlas-grid.journey.ts`（选会话→制图 tab→展开工作台→填表→预览 2×3·6 幅→提交→结果面板 6 幅 ≥4 + 断言提交体 grid_sheeting）+ registry 末尾 1 行 ｜ changed-lanes 19 passed（disk ⊆ registry 双向门禁）；j63 三跑定稿：run1 失败（新 shell 无 sessionId → toast 提前 return，补「历史记录→选 s-j1」真实链路）→ run2 失败（正则撞「删除会话」按钮，改 `^` 锚定，j22 同款）→ **run3 passed (4.5s)** ｜ 完成
- R5 ｜ WP3 文档：ADR-0327（`docs/adr/0327-atlas-grid-workbench.md`，Status: 已实现，D1-D5）+ 用户指南「如何请求」改三入口 + 边界补 REST includeIndex 未放行披露 ｜ — ｜ 完成
- R6 ｜ 契约刷新：`API_CONTRACT_FIELDS_UPDATE=1` 重生成字段快照（diff = `POST /api/v1/atlas/jobs` +1 行 `grid_summary` + 新端点块 `preview-grid`，**纯加性**）+ `python scripts/gen_api_docs.py` 刷新 api-docs.md 目录区（+1 行） ｜ field_contract 全绿；`tests/test_api_docs_drift.py` 3 passed ｜ 完成
  - 基线偏差（非本目标引入）：`tests/unit/api_contract/test_response_model_coverage.py` 失败 —— 22 个缺 response_model 端点为 master `fdb208fb4` 既有债务（P1 波认领），干净 master 复核同败（`../wt-baseline-check-1205` 已清理）；本目标 `preview-grid` **不在**清单内（带 response_model）。
- R7 ｜ 独立对抗 review（第 3 个只读 subagent）→ **ACCEPT-after-fixes：P0×0 / P1×1 / P2×6，全部清偿** ｜ P1-1 错误信封字段（`detail.code`→`data.code` 主读 + legacy 兜底，fixture/ADR 同步）；P2-1 本地 bbox 码序对齐后端；P2-2 截图入库（j63 串行重跑 1 passed 7.5s 产出 148KB png）；P2-3 清陈旧 `__pycache__`；P2-4 越界披露维持；P2-5 ERROR_KEYS 补 2 码（zh/en 同键）；P2-6 REST 补 pageBudget×grid 帽测试（8→9 用例） ｜ 清偿后：REST 9 passed（合跑 Oracle **101 passed**）/ vitest 21 passed / typecheck+lint+ruff 0 ｜ 完成
- R8 ｜ 终态终验 ｜ `pnpm run test:ci --maxWorkers=2` 连续两遍 + `pnpm run build` 终验一次 ｜ build exit=0；test:ci：pre-fix 首跑绿 → 终态 pass1 **1 failed**（`components/data-import/import-workbench.test.tsx`「P1：保存解释计划」断言 mock 调用次数 2≠1——与本目标零交集的时序敏感用例，隔离复跑 3×13 passed，终态 pass2 全绿）→ **pass2 + pass3 连续两遍绿**（766 files / 7128 passed + 1 expected fail，两遍间零代码变更）；`pnpm run build` 终验 exit=0（Next 编译通过） ｜ 完成
- R9 ｜ 收尾 ｜ rebase 预检（origin/master 仍 `fdb208fb4`，no-op）→ commit `8867f1c95` → push → PR 创建（不合并、不等 CI） ｜ **PR #2360**: https://github.com/WindWang2/webgis-ai-agent/pull/2360 ｜ 完成（goal-loop 结束：15 轮内，无未清偿 P0/P1；worktree `../wt-20261205-p3` 按任务书保留）

## 终验命令总表（2026-12-05/06 实测，全部亲自运行）

| 验收项 | 命令 | 结果 |
|---|---|---|
| REST+批次 Oracle ≥16（REST ≥4） | `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q` | **101 passed**（两遍一致；新增 REST 9 ≥4） |
| 前端 vitest ≥6 | `pnpm vitest run components/atlas` | 11 passed（表单 8 + 结果 3） |
| Playwright j63 | `pnpm exec playwright test e2e/journeys/j63-atlas-grid.journey.ts --project=journeys --workers=1` | 1 passed（7.5s）+ 截图 |
| key-completeness | `pnpm vitest run test/i18n/key-completeness.test.ts` | 10 passed |
| `: any` 零命中 | `rg -n ": any" frontend/components/atlas frontend/lib/api/atlas-jobs.ts` | 0 命中 |
| 边界 | `git diff --name-only origin/master` 核对禁区清单 | 零违规 |
| lint/typecheck | `pnpm run lint` / `pnpm run typecheck` | 双 0 退出码 |
| test:ci 连续两遍 | `pnpm run test:ci --maxWorkers=2` | pass2+pass3 连续绿（pass1 flaky 已定位，与本目标零交集） |
| build 终验 | `pnpm run build` | exit=0 |
| 契约 | field_contract + api_docs_drift + 快照 diff | 纯加性；drift 3 passed；response_model 22 端点失败 = master 既有（复核取证） |
| ruff | `ruff check app/ tests/ main.py manage.py` | 0（0.16.8 CI pin + 0.17.6 双版本） |
| diff-check | `git diff --check origin/master` | 通过 |
| ADR/指南 | 0327 Status: 已实现；用户指南三入口 | 完成 |

