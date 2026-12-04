# BASELINE — GOAL-20261204-P3 Workflow Run Compare + Templates + Editor Debt

- 基线：origin/master `d73b0d47d`（2026-12-04，PR #2353 merge）；worktree `../wt-20261204-p3`，分支 `zcode/p3-workflow-compare-templates-editor-debt-20261204-d73b0d47`。
- 开局三读完成（2026-12-04）：
  - master 日志 20 条；基线未前移。
  - open PR 仅 #2354（support-transform），占用面与任务书一致（`app/main.py`、`docs/api-docs.md`、`tests/quality/snapshots/*`、`frontend/app/page.tsx`、`frontend/lib/i18n/messages.ts`、`frontend/messages/*/supportTransform.json`、`scripts/generate_endpoint_scope_matrix.py` 等）。
  - `planning/GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR/{REVIEW,DECISIONS,PR_BODY}.md`、`docs/adr/0317-workflow-orchestrator.md`（未被改号，仍在 0317）、CONTEXT.md Workflow 条目。
- 已核对事实（实测）：
  - 双运行域：①`WorkflowRun`（`app/models/project.py:150`，workflow_id 域，`execution_trace`/`run_manifest`/`graph_snapshot` 承载步骤级数据）——本目标 compare 的数据面；②V5 `workflow_instances`（package 域）——不属本目标。
  - `run_manifest` 形状：`{graph_fingerprint, inputs, inputs_digest, input_dataset_fingerprints, steps[{step_id,tool_name,tool_version,status,capability,algorithm,args}], tool_versions, artifacts[{id,producing_step,artifact_type,format,crs,content_fingerprint,storage_ref}]}`（`app/services/provenance/manifest.py:163-245`）；`execution_trace` 条目 `{step_id,tool_name,tool_version,status,duration_seconds,args,result_summary,error_code?}`（`workflow_engine.py:665-679`）。
  - 既有 `WorkflowEngine.compare_runs`（`workflow_engine.py:1728`，dict 版溯源对比，POST `/projects/{pid}/runs/compare`）与本目标 step 级 `diff_runs` 互补不冲突。
  - graph 步骤：`WorkflowStepSpec`（`app/schemas/project_schema.py:81`：step_id/tool_name/args_template/input_bindings/dependencies/capability…）；`compute_graph_fingerprint`（`app/services/provenance/fingerprint.py:83`）。
  - 前端：WorkspaceView 状态机（`use-workflow-workspace.ts:53`）；编辑器宿主 `project-tab.tsx:24,382`（静态 import，唯一）；store 桥 `uiSlice.ts:191` + `use-workflow-workspace.ts:508-516`；保存 `saveWorkflowDraft` PUT（`workflow-compiler.ts:184`）；i18n 三重闸（key-completeness 测试）；j62 journey stub 模式。
- 关键边界裁决：`app/api/routes/workflow_compiler.py` 属禁区（不可改），故 WP3-5（base_revision→409）落在自有新路由文件（见 DECISIONS D3）。
