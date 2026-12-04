# LEDGER — GOAL-20261204-P3-WORKFLOW-COMPARE-TEMPLATES-EDITOR-DEBT

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | worktree + pnpm install + venv 复用 + 开局三读 + 双审计 subagent | `git log`、`gh pr list/view 2354`、venv import 检查 | 通过 | 实现 WP1 后端 |
| 1 | WP1 后端：`compare.py`（diff_runs 纯函数 + RunDiff pydantic，含 summary.unavailable_fields 聚合披露）+ `workflow_compare.py`（GET compare，守卫 404 / 422 RUN_WORKFLOW_MISMATCH） | diff_runs 冒烟（确定性/新增/重排/参数/状态/耗时/绑定）+ `test_run_compare.py` 8/8 | 通过 | WP2 后端 |
| 2 | WP2/WP3 后端：`templates.py`（哨兵行存储）+ `workflow_templates.py`（3 模板路由 + POST revisions base_revision→409）+ main.py 2 行 include + list_project_workflows 排除哨兵（NULL 三值逻辑修复） | `test_templates_service.py` 7/7 + `test_workflow_compare_templates_routes.py` 9/9；全量回归 `tests/unit/workflow_runtime + workflow_compiler` 456 passed | 通过 | 前端 |
| 3 | 前端 lib（compare.ts / templates.ts / workflow-compiler 扩展 saveWorkflowRevision+TTL）+ RunCompareView + TemplateGallery + panel（switch/合并/禁用/冲突）+ hook（TTL/editorError/conflict）+ project-tab（dynamic 懒加载/页签/错误重试）+ uiSlice/hud-types（issuedAt）+ i18n zh/en | typecheck 双 tsconfig 退出码 0；lint `--max-warnings 0` 退出码 0；`: any` 0 命中；editor 域 vitest 17/17 + project-tab 集成 2/2 | 通过 | master 既有红修复 + 全量验证 |
| 4 | master 既有红修复：task-supply-panel.tsx 4 处 `tCommon('common.*')` 双前缀 → 裸键（#2351 修复在合并中丢失，先例披露） | key-completeness 10/10 通过 | 通过 | 全量 test:ci ×2 + 契约闸 |
| 5 | 契约派生物：api_contract_fields.json（+97 行，0 删除；含 9 个基线期未登记端点——漂移披露，rebase 后再刷新）+ api-docs.md（903→908）+ endpoint-scope-matrix.csv（+5 行） | 三闸 14/14 passed | 通过 | test:ci 两遍 + build |
| 6 | P3-1 合并语义顺序竞态修复（自查发现：continuation 先清标记 → effect 全量重置吞键入；改为快照由 effect 消费裁决 + workflow.id 导航重置 + ref 模式过 exhaustive-deps）+ j62 第二用例（对比视图 + 模板库，截图存档 docs/assets/adr-0324-*.png） | editor 域 vitest 19/19；lint 退出码 0；j62 两用例 passed（runPolls=2、baseRevision=1）；typecheck 双 tsconfig 退出码 0 | 通过 | review subagent + test:ci ×2 + build |
| 7 | 首遍 test:ci 中途被源码修复作废 → 停止，排序改为 review→修复→test:ci×2→build | TaskStop 确认 | 通过（纪律修正） | 等 review |
| 8 | 独立 review（subagent C）ACCEPT-AFTER-FIXES（P0×0/P1×1/P2×5/P3×8）→ P1-1 kill-switch 门控 + P2×5（模板行 revisions 404 / context-summary 哨兵 / 规范化持久化 / indexer 哨兵 / 测试补齐 4）+ P3 采纳 6（with_for_update / tiebreaker / deepcopy / name 合并保护 / 冲突重载按钮 / ADR 措辞），记录 3（DECISIONS D6） | 后端 workflow 域 459 passed；knowledge+契约 39 passed；project API 27 passed；hook 409 用例 + 路由负路径 ×3 全绿；typecheck/lint 退出码 0 | 通过 | 终验 |
| 9 | 终验开始：test:ci ×2 + build（chunk 断言）+ j62 复跑 | **第一遍：junit 7111 tests / 0 failures / 0 errors** | 通过（1/2） | 第二遍 + build |
| 10 | 终验收口：test:ci 第二遍 + build + chunk 断言 + j62 复跑 | **第二遍：7111/0/0（与第一遍逐字一致）**；`pnpm run build` 退出码 0；编辑器独立 chunk `4785.*.js`（main-app/layout 不含编辑器串）；TemplateGallery 独立 chunk `3775.*.js`；j62 两用例第二遍 **2 passed**（截图 00:40 重写） | 通过 | commit + rebase + PR |

## 终验证据汇总（Oracle 全表）

| 验收项 | 命令 | 结果 |
|---|---|---|
| workflow_runtime ≥12（compare ≥6、templates ≥6） | `pytest tests/unit/workflow_runtime --no-cov -q` | 459 passed（compare 8 + templates 服务 7 + 路由 12 = 新增 27） |
| 路由 ≥4（含 422 与非本人拒绝） | 同上（test_workflow_compare_templates_routes.py） | 12 passed |
| 编辑器 vitest ≥10（7 项债各 1） | `pnpm vitest run`（editor 域 + hook + project-tab 集成） | 20/20 passed |
| Playwright j62 扩展 | `npx playwright test e2e/journeys/j62-*.journey.ts --workers=1` | 2 passed ×2 遍 |
| key-completeness | `pnpm vitest run test/i18n/key-completeness.test.ts` | 10/10 passed |
| `: any` 0 命中 | `rg -n ": any" frontend/components/workflow/editor frontend/lib/workflow/compare.ts frontend/lib/workflow/templates.ts` | 0 命中 |
| lint / typecheck | `pnpm run lint` / `pnpm run typecheck` | 双双退出码 0 |
| test:ci 连续两遍 | `pnpm run test:ci --maxWorkers=2` | 7111 tests / 0 failures ×2 |
| build 终验 + 独立 chunk | `pnpm run build` | 退出码 0；编辑器 chunk 4785 独立 |
| 契约快照 | `API_CONTRACT_FIELDS_UPDATE=1 pytest ...` + 三闸 | 14 passed（+14 条目 0 删除，披露见 ADR） |
| api-docs / scope matrix | `python scripts/gen_api_docs.py` / `generate_endpoint_scope_matrix.py` + drift 测试 | 通过（903→908） |
| ADR-0324 / CONTEXT / UBQ | 文件存在性与内容 | `docs/adr/0324-*.md` Status: 已实现；CONTEXT.md Workflow 条目补模板/运行对比；UBQ +3 词条 |
| 独立 review | subagent C | ACCEPT-AFTER-FIXES → P1/P2 全清偿（REVIEW.md） |
