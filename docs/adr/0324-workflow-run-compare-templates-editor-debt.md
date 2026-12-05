# ADR-0324：工作流运行对比 + 模板库 + 编辑器评审债清偿

日期：2026-12-05 · 状态：已实现

## 背景

ADR-0317 落地编排器后仍有三块缺口：① 两次运行之间只有溯源面 dict 对比（`WorkflowEngine.compare_runs`，POST /runs/compare），没有步骤级 typed 差异与并排视图；② 可复用的配方无法保存为模板、也无法从模板实例化；③ #2351 评审记录了 7 项 P3 债（保存键入覆盖、store 桥无过期、panel 非懒加载、aria-pressed 语义、双标签 last-write-wins、加载失败滞留 loading、编辑器内运行无端到端）。约束不变：前端零新增依赖；`app/api/routes/workflow_compiler.py` 与 `workflow_runtime/{service,registry,estimate,store}.py` 属他人所有不可改；`app/main.py` 只加 2 行 include_router。

## 决策

1. **运行对比作用于 WorkflowRun 域、纯函数、诚实降级**。`workflow_runtime/compare.py::diff_runs(run_a, run_b)` 输入两个 run 投影（ORM 行/Namespace/dict 三态兼容），产出 pydantic `RunDiff`：新增/删除/重排步骤、逐步骤状态/耗时（整数毫秒）/产物指纹（manifest artifacts 按 producing_step 聚合）/参数（脱敏 args → args_template 兜底）/绑定变化 + run 级 inputs_changed + 摘要（含 `unavailable_fields` 聚合披露）。全部列表按键排序 → 两次 diff 逐字节相等（确定性）。路由 `GET /projects/{pid}/workflows/{wid}/runs/compare`（只读、强制认证、`get_project_with_auth` 404、跨 workflow run → 422 `RUN_WORKFLOW_MISMATCH`）。前端 `lib/workflow/compare.ts` + `RunCompareView`（`role="table"` + caption + `th scope` + 差异行文字化种类标签 + `data-diff` 标记，键盘可达），入口在 run-inspector「对比另一次运行」，编辑器内嵌 slot 与 run 视图共用。
2. **模板 = 既有 `workflows` 表哨兵行，零迁移**。`created_from_session="workflow-template"`（uuid 形态真实 session id 不冲突；`idx_workflow_session` 使过滤廉价；NULL 行显式放行——SQL 三值逻辑）。`save_template` 校验 `inputs_schema.properties` 非空（422 `PARAMS_NOT_NAMED`）、`ref:` 步骤原样保留并记 `ref_bindings`、溯源写 `graph_spec.metadata.template`；`list_templates` 读守卫 + 哨兵过滤（`list_project_workflows` 加一行排除哨兵，模板不混入工作流列表）；`instantiate_template` 经既有 `ProjectService.save_workflow` 逐字节复制 → version=1 草稿、graph 指纹与模板一致。路由三件：`POST .../workflows/{wid}/templates`、`GET .../workflow-templates`、`POST .../workflow-templates/{tid}/instantiate`。前端 `templates.ts` + `TemplateGallery`（列表/保存/实例化 → openEditor），入口为项目视图工作流面板组「工作流 | 模板库」页签（role=tablist）。
3. **条件修订保存（P3-5）落自有路由**。既有 PUT（workflow_compiler.py）不可改 → 新 `POST /projects/{pid}/workflows/{wid}/revisions`（REST 语义：向修订集合 POST 条件创建），body 带 `base_revision`，比对 `workflow.version` 不符 → 409 `WORKFLOW_REVISION_CONFLICT`（service 层抛 HTTPException 有仓库先例）。前端保存切至 `saveWorkflowRevision`；409 → `workflow-editor-conflict` role=alert 提示「有更新版本」。已知 TOCTOU 窗口（check 与 publish 非同事务）：目的是检测并提示，硬保证仍由不可变修订链兜底；PUT 保留兼容。
4. **评审债其余 5 项**：P3-1 保存飞行中键入保留（panel `docAtSaveStart` 快照 + reset effect 跳过合并语义）+ `saveBusy` 时参数输入禁用；P3-2 store 桥请求带 `issuedAt`（TTL 15s，纯函数 `isEditorRequestExpired`，消费方超龄只清不消费，遗留形状 fail-closed）；P3-3 `WorkflowEditorPanel` 改 `next/dynamic` 懒加载（kill-switch 语义不变，编辑器独立 chunk）+ TemplateGallery 同法；P3-4 画布节点 `role="button" aria-pressed` → `role="switch" aria-checked`；P3-6 编辑器加载失败独立错误态（`editorError` + `reloadEditor` + role=alert 重试卡）；P3-7 j62 扩展「点运行 → run-inspector 出现 → 轮询到 completed」（journey 内 stub POST run + GET run detail 两段）。
5. **master 既有红一并修复**（披露）：`task-supply-panel.tsx` 4 处 `tCommon('common.*')` 双前缀（`useT('common')` 已限命名空间）→ 改裸键——#2351 评审记录过同款修复，在合并中丢失；不修则 key-completeness 门红（i18n 键集一致性是本目标验收项）。

## 边界

- 不新增前端依赖；不改 package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts/e2e helpers registry。
- 不改 `workflow_compiler/**`（routes+services）、`workflow_runtime/{service,registry,estimate,store}.py`、replay、pi_post_dispatch；`app/main.py` 恰 +2 行 include_router。
- 不做定时触发/Webhook/跨项目共享模板/运行级自动重跑；不改 Workflow 执行语义与 Plan→Workflow 路径。
- 派生契约物（`api_contract_fields.json`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`）按脚本重生成：api-docs 端点数 903→908（恰本目标 5 端点）；字段契约快照新增 14 个端点条目 = 本目标 5 + 9 个**基线期已存在但快照未登记**的端点（model-authoring ×5、map-comparison refs、workflows GET/PUT、from-session POST 等——基线漂移，0 删除 0 修改）；与开放 PR #2354 的同名文件冲突按任务书既定「rebase 后重新刷新」解决。

## 兼容与回滚

全部增量：删除 `compare.py`/`templates.py` 两个服务、两个路由文件、main.py 2 行、前端 compare.ts/templates.ts/两组件 + 挂载点各行即整体回退；哨兵模板行是普通 workflows 行，回退后仅显示为工作流（无语义损坏）。既有 PUT 与 POST /runs/compare 零改动。

## 验证

- `pytest tests/unit/workflow_runtime`：compare 8（确定性×2、增删/重排、状态/耗时/指纹、参数/绑定、不可得降级、identical、dict 三态）+ templates 7（哨兵行+ref 记录、未命名化 422、写守卫、列表互斥、实例化指纹一致、ref 原样、未知/他人 404）+ 路由 9（200 形状/422/404/非本人 404/模板三端点/409 冲突）。
- 编辑器 vitest 19（7 项债各 ≥1 + RunCompareView 3 + TemplateGallery 3 + ProjectTab 懒加载/错误重试集成 2）；i18n key-completeness 10/10；typecheck/lint 退出码 0；`: any` 0 命中；test:ci ×2；build 终验 + 编辑器独立 chunk；j62 扩展版 Playwright。
