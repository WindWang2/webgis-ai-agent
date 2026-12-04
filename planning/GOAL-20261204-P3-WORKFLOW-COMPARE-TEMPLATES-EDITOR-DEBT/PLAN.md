# PLAN — GOAL-20261204-P3

## WP1 运行对比（后端 + 前端）
1. `app/services/workflow_runtime/compare.py`：pydantic `RunDiff/StepChange/StepReorder/RunDiffSummary`；纯函数 `diff_runs(run_a, run_b)`：
   - 步骤全集 = graph_snapshot 步骤 ∪ manifest steps ∪ execution_trace step_id；
   - `steps_added` / `steps_removed`（按 step_id 排序）；`steps_reordered`（两 run 声明序位次不同，含 index_a/index_b）；
   - `step_changes`：status（trace→manifest 兜底）、duration（trace `duration_seconds`×1000 四舍五入为整数毫秒，缺 → unavailable）、产物指纹（manifest artifacts 按 producing_step 聚合 content_fingerprint，缺 → unavailable）、params（manifest step args → graph args_template 兜底，变更键排序）、bindings（graph_snapshot step input_bindings，变更键排序）、tool 变更；
   - run 级：`inputs_changed`（input_bindings 键差异）、状态与指纹摘要；
   - `summary`：计数 + `identical` 布尔；确定性：所有列表按键排序，两次 diff 结果逐字段相等。
2. `app/api/routes/workflow_compare.py`：`GET /api/v1/projects/{project_id}/workflows/{workflow_id}/runs/compare?run_a=&run_b=`；守卫 `get_current_user` + `ProjectService.get_project_with_auth`（404）；两 run 按 `(project_id, id in (a,b))` 查询——查不到 → 404（不泄漏跨项目存在性）；同项目但 workflow 不符 → 422 `{"code": "RUN_WORKFLOW_MISMATCH", ...}`。
3. `app/main.py` +1 行 include_router。
4. 前端 `frontend/lib/workflow/compare.ts`（API 边界 + wire→view 纯投影）+ `frontend/components/workflow/editor/RunCompareView.tsx`（入口按钮「对比另一次运行」→ 选择 peer → 并排两列表格 `role="table"`/caption/th scope、差异行高亮 data-diff、全键盘可达）；挂载在 `run-inspector.tsx` 既有 ComparePanel 之下（编辑器内嵌 slot 与 run 视图同时可用）。

## WP2 模板库（后端 + 前端）
1. `app/services/workflow_runtime/templates.py`：模板 = 既有 `workflows` 表行 + `created_from_session = WORKFLOW_TEMPLATE_SENTINEL`（零迁移，见 DECISIONS D1）：
   - `save_template`：写守卫 `get_project_for_write`（404）→ 源 workflow 存在性（404）→ 校验 `inputs_schema.properties` 非空（422 `PARAMS_NOT_NAMED`）→ 复制 graph_spec/inputs_schema 建模板行 + `_publish_revision`；`ref:` 步骤原样保留，`ref_bindings` 扫描返回；
   - `list_templates`：读守卫 → sentinel 过滤 → 模板视图（含 step_count/ref_bindings）；
   - `instantiate_template`：写守卫 → 模板行必须 sentinel + 同项目（404）→ `ProjectService.save_workflow` 复制为 version=1 新草稿（graph 逐字节同 → graph_fingerprint 与模板一致）。
2. `ProjectService.list_project_workflows` +1 行：排除 sentinel 行（模板不出现在工作流列表）。
3. `app/api/routes/workflow_templates.py`：`POST /projects/{pid}/workflows/{wid}/templates`、`GET /projects/{pid}/workflow-templates`、`POST /projects/{pid}/workflow-templates/{template_id}/instantiate`（均显式 response_model）。
4. `app/main.py` +1 行 include_router（共 2 行，达成上限）。
5. 前端 `frontend/lib/workflow/templates.ts` + `frontend/components/workflow/editor/TemplateGallery.tsx`（列表 / 保存 / 实例化；实例化成功回调宿主 openEditor）；入口：项目视图工作流区头部「工作流 | 模板库」标签（ProjectTab 局部状态）。

## WP3 编辑器评审债（7 项，每项 vitest ≥1）
1. 保存期间键入被覆盖：panel `pendingSaveRef`（保存飞行中 reset effect 跳过 doc/name 重置）+ `saveBusy` 时参数输入 disabled；vitest 锁「保存未决期间二次键入在完成后保留」。
2. store 桥过期：`workflowEditorRequest` 增加 `issuedAt`；`workflow-compiler.ts` 纯函数 `isEditorRequestExpired(request, now, ttlMs)`；workspace 消费 effect 过期即清不发；vitest 锁过期路径 + producer 带时间戳。
3. panel 非懒加载：`project-tab.tsx` 改 `next/dynamic`（`ssr:false` + loading 兜底）；kill-switch 分支语义不变；build 产物验证编辑器独立 chunk。
4. `aria-pressed` → `role="switch"` + `aria-checked`（画布节点选中态）；vitest 断言新语义。
5. 双标签并发保存：新路由 `POST /projects/{pid}/workflows/{wid}/revisions`（放 `workflow_templates.py`，DECISIONS D3）：body 带 `base_revision`，服务层比对 `workflow.version` 不符 → 409 `WORKFLOW_REVISION_CONFLICT`（service 抛 HTTPException，仓库先例 `auth_history_bridge.py:50`）；前端 `saveWorkflowRevision` + 409 → `workflow-editor-conflict` 提示「有更新版本」；vitest 锁 409 UI 路径。
6. 编辑器加载失败文案：hook 增加 `editorError` + `reloadEditor`（重载代数）；project-tab 编辑器视图三态（loading/error+retry/panel）；i18n zh/en；vitest 锁错误态渲染。
7. 编辑器内运行端到端：j62 扩展「点运行 → run-inspector 出现 → 轮询到 completed」；journey 内 stub POST run + GET run detail（running→completed 两段）。

## 验证序列
后端 pytest（compare/templates/路由）→ 契约快照重生成 + contract/api-docs-drift/endpoint-scope-matrix → 前端 vitest（编辑器 ≥10 旅程）→ lint/typecheck → test:ci ×2 → build（chunk 断言）→ ADR-0324 + CONTEXT.md → 独立 review → rebase → PR。
