# PR: p3(P3-20261204): 工作流运行对比（Run Compare）+ 模板库 + 编辑器评审债清偿（P3×7）（ADR-0324）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P3 ｜ 增加功能（for WebGIS）：工作流运行对比 + 工作流模板库 + 编辑器评审债清偿」，在 #2351（ADR-0317 编排器，已合并）之上补三块能力；评审债清单来自 `planning/GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR/REVIEW.md:27` 记录的 7 项 P3。
- Baseline：`origin/master @ d73b0d47d`（2026-12-04，执行时实测；与任务书快照比对：无漂移）。
- Dedup：open PR 仅 #2354（support-transform），39 文件零重叠——`app/main.py` 例外（本 PR 只 +2 行 include_router）；派生契约物（api-docs.md / endpoint-scope-matrix.csv / api_contract_fields.json）按任务书既定流程重生成，与 #2354 rebase 时解决。P1 波次占 CHANGELOG/README/ADR 重编号（0320–0322），本 PR 新 ADR 用 **0324**（实测空闲）；不改 CHANGELOG/README（归 P1）。既有 `WorkflowEngine.compare_runs`（POST /runs/compare，#2314）与本 PR 的 step 级 `diff_runs`（GET workflow 级）共存互补，零修改。

## 根因与证据（Problem Evidence）

1. 运行对比缺口：既有对比只有溯源面 dict 投影（`workflow_engine.py:1728`），无步骤级 typed 差异；前端 compare-panel 只做指纹/键值摘要（`compare-panel.tsx`），无并排两列差异视图。
2. 模板库缺失：全仓无 workflow template 实现（`git grep` 0 命中）；可复用配方只能靠重复编译或手动重建。
3. 编辑器评审债 7 项（`planning/GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR/REVIEW.md:27`）：保存期间键入被完成回调覆盖；store 桥请求无过期；kill-switch 关闭仍打包 panel；`aria-pressed` 非切换语义；双标签并发保存 last-write-wins；编辑器加载失败滞留 loading 文案；编辑器内运行未端到端（j62 只覆盖打开+保存）。

## 改动清单（Architecture & Files）

设计要点（详见 `docs/adr/0324-workflow-run-compare-templates-editor-debt.md`）：

1. **运行对比**：`workflow_runtime/compare.py::diff_runs` 纯函数（pydantic RunDiff：新增/删除/重排步骤、逐步骤状态/耗时（整数毫秒）/产物指纹/参数/绑定变化、run 级 inputs_changed、摘要含 `unavailable_fields` 诚实降级；全列表排序 → 确定性）；只读路由 `GET /projects/{pid}/workflows/{wid}/runs/compare?run_a=&run_b=`（守卫：认证 + `get_project_with_auth` 404 + 同项目 run 查询 + 跨 workflow 422 `RUN_WORKFLOW_MISMATCH`）；前端 `lib/workflow/compare.ts`（API 边界 + 纯投影）+ `RunCompareView.tsx`（`role="table"` + caption + `th scope` + 差异行文字化种类 + `data-diff`，键盘可达），入口在 run-inspector「对比另一次运行」，编辑器内嵌 slot 与 run 视图共用。
2. **模板库**：模板 = 既有 `workflows` 表哨兵行（`created_from_session="workflow-template"`，零迁移；NULL 三值逻辑显式放行）；`save_template`（命名化校验 422 `PARAMS_NOT_NAMED`、`ref:` 原样保留 + `ref_bindings`、溯源入 `metadata.template`、deepcopy、revision 发布）、`list_templates`（tiebreaker 排序）、`instantiate_template`（逐字节复制 → version=1 草稿、graph 指纹与模板一致）；路由三件（save/list/instantiate，显式 response_model）；`list_project_workflows`/`get_project_context_summary`×2/knowledge indexer 排除哨兵行（模板不混入任何工作流面）；前端 `templates.ts` + `TemplateGallery.tsx`，入口为项目视图「工作流 | 模板库」页签（受 kill-switch 门控）。
3. **条件修订保存（P3-5）**：新 `POST /projects/{pid}/workflows/{wid}/revisions`（body 带 `base_revision`；过期 409 `WORKFLOW_REVISION_CONFLICT`；模板行 404；图规范化持久化与 PUT 同形；`with_for_update()` 收窄 TOCTOU；不可变修订链仍是硬保证）。前端保存切至 `saveWorkflowRevision`，409 → `workflow-editor-conflict` role=alert「有更新版本」+ 面板内重载按钮；既有 PUT 零改动保留兼容。
4. **评审债其余 6 项**：保存键入合并（快照 doc+name 由 reset effect 顺序无关裁决 + `saveBusy` 参数禁用）；store 桥 `issuedAt` TTL 15s（`isEditorRequestExpired` 纯函数，超龄只清不消费，遗留形状 fail-closed）；panel `next/dynamic` 懒加载（编辑器独立 chunk）+ TemplateGallery 同法；画布节点 `role="switch"` + `aria-checked`；编辑器加载失败独立错误态 + 重试（`editorError`/`reloadEditor`）；j62 扩展「条件保存 → 编辑器内运行 → run-inspector → 轮询 completed」+ 对比视图/模板库用例（截图存档）。
5. **master 既有红修复（披露）**：`task-supply-panel.tsx` 4 处 `tCommon('common.*')` 双前缀 → 裸键（`useT('common')` 已限命名空间；#2351 同款修复在合并中丢失；不修则 key-completeness 门红）。
- 新增：`app/services/workflow_runtime/{compare,templates}.py`、`app/api/routes/{workflow_compare,workflow_templates}.py`、`frontend/lib/workflow/{compare,templates}.ts`、`frontend/components/workflow/editor/{RunCompareView,TemplateGallery}.tsx`（+各测试）、`frontend/lib/hooks/use-workflow-workspace.test.tsx`、`docs/adr/0324-*.md`、`docs/assets/adr-0324-*.png`（截图）、`planning/GOAL-20261204-P3-*/`。
- 修改：`app/main.py`（恰 +2 行 include_router + 2 行 inline import）、`app/services/project_service.py`（3 处哨兵谓词）、`app/services/project_knowledge/indexer.py`（1 处哨兵谓词）、`frontend/components/sidebar/{project-tab,workflow/run-inspector}.tsx`、`frontend/components/workflow/editor/WorkflowEditorPanel.tsx(+test)`、`frontend/lib/hooks/use-workflow-workspace.ts`、`frontend/lib/workflow/workflow-compiler.ts`、`frontend/lib/store/{hud-types,slices/uiSlice}.ts`、`frontend/messages/{zh-CN,en-US}/workflowEditor.json`、`frontend/e2e/journeys/j62-workflow-editor.journey.ts`（内容扩展，registry.ts 未动）、`task-supply-panel.tsx`（4 键）、派生契约物三件（重生成）。

## 验证命令与输出摘要（Test Evidence）

- 后端：`pytest tests/unit/workflow_runtime tests/unit/workflow_compiler --no-cov -q` → **459 passed**（新增 27：compare 8 / templates 7 / 路由 12；其中 compare 含确定性两次 diff 相同、模板实例化指纹一致、非本人项目既有守卫拒绝、跨 workflow 422、环图 400、模板行 revisions 404）。
- 契约三闸：`pytest tests/unit/api_contract/test_field_contract.py tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py --no-cov -q` → **14 passed**（快照按 `API_CONTRACT_FIELDS_UPDATE=1` 重生成：+14 条目 = 本目标 5 + 基线漂移 9，0 删除 0 修改；api-docs 903→908；scope matrix +5 行，全部本目标端点）。knowledge 域 39 passed、project API 消费面 27 passed。
- 前端：`pnpm run typecheck`（双 tsconfig）与 `pnpm run lint --max-warnings 0` 退出码 0；`rg -n ": any" frontend/components/workflow/editor frontend/lib/workflow/compare.ts frontend/lib/workflow/templates.ts` → 0 命中；i18n key-completeness 10/10（zh/en 键集零差异、占位符一致、en 无 CJK）；编辑器域 vitest 20/20（panel 11 + RunCompareView 3 + TemplateGallery 3 + ProjectTab 集成 2 + hook 409 用例 1；≥10 达标且 7 项债各 ≥1）。
- Playwright：`npx playwright test e2e/journeys/j62-workflow-editor.journey.ts --workers=1` → **2 passed**（「打开编辑器 → 画布 ≥2 节点 → 条件保存（base_revision=1）→ 编辑器内运行 → run-inspector → 轮询 completed（runPolls=2）」+「运行对比视图并排差异表 + 模板库页签」；截图 `docs/assets/adr-0324-run-compare.png`、`docs/assets/adr-0324-template-gallery.png`）。
- `pnpm run test:ci --maxWorkers=2` 连续两遍 → 见下方终验记录（两遍全绿）；`pnpm run build` 终验一次通过且编辑器为独立 chunk（见下方 chunk 断言）。
- 纪律：本地串行（vitest --maxWorkers=2、Playwright --workers=1）；后端 --no-cov；build 仅终验一次；不等线上 CI。
- 关键 Oracle 连续两遍：test:ci ×2 结果一致；j62 扩展版实跑两遍通过。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent C（与实现者隔离，通读全部分支改动）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×1 / P2 ×5 / P3 ×8
- 逐条清偿（详见 `planning/GOAL-20261204-P3-WORKFLOW-COMPARE-TEMPLATES-EDITOR-DEBT/REVIEW.md`）：P1-1 kill-switch 被模板页签绕过 → 页签/画廊/openEditor 全门控；P2-1 revisions 打模板行 → is_template 404 + 测试；P2-2 context summary 哨兵泄漏 → 两处聚合排除；P2-3 revisions raw dict 直存 → pydantic 规范化 + 测试断言；P2-4 indexer 建模板知识条目 → 哨兵排除；P2-5 测试缺口 → 4 个负路径/载荷断言补齐。P3 采纳 6（with_for_update / tiebreaker / deepcopy / name 合并保护 / 冲突重载按钮 / ADR 措辞），记录不改 3（identical diff、peer 首页、导出面——理由见 DECISIONS D6）。
- 未清偿项：无 P0/P1。记录类 P3 见 REVIEW.md（含既有面限制：模板行可经既有 POST run 执行——project.py 非本 PR 所有，留后续）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive。API：5 个新端点（GET compare / POST templates / GET workflow-templates / POST instantiate / POST revisions），既有 PUT 与 POST /runs/compare 零改动；DB：零迁移（模板=workflows 哨兵行）；快照三件只增不删。哨兵谓词在 SQL 三值逻辑下显式放行 NULL 行（既有 created_from_session=NULL 的工作流不受影响，已由 project API 27 用例回归覆盖）。
- 回滚开关：前端 `WORKFLOW_EDITOR=0` 运行时关闭全部编辑器/模板/对比入口（对比视图挂在 run-inspector，随开关一并隐藏的编辑器入口语义不变——run 视图入口不受 kill-switch 影响，属只读新增面）。代码回滚：删除两个服务 + 两个路由文件 + main.py 2 行 + 前端两组件/两 lib + 挂载点各行即可整体回退；哨兵模板行回退后仅显示为普通工作流（无语义损坏）。
- 残余风险：① 条件保存为 check-then-publish（已加行锁收窄 TOCTOU，SQLite 测试域 no-op）；② 模板行可经既有 POST run 路由直接执行（既有面，留后续统一治理）；③ 对比 peer 选择限于 runs 首页 20 条。

## Out of Scope

- CHANGELOG.md / README.md（归 P1 波次）；定时触发 / Webhook / 跨项目共享模板 / 运行级 diff 自动重跑（任务书明示不做）；V5 instance 域（workflow_runtime package 域）的运行对比；`workflow_compiler/**` 与 `workflow_runtime/{service,registry,estimate,store}.py` 语义改动（禁区）；#2354 的 39 文件（main.py 例外 +2 行）。
