# PR: feat(p4): WebGIS 可视化工作流编排器（会话轨迹 → Workflow 草稿 → 可编辑 DAG → workflow_runtime，无新增前端依赖）（ADR-0317）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P4 goal 任务书（`/goal-loop` 模式，GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR）；无前置 PR 依赖。
- Baseline：`origin/master @ ca20baee6`（2026-12-04 实测）。**与任务书快照比对：master 已前移**（任务书基线 `bf00e4a10`，期间 #2343/#2344/#2314/#2345/#2346 合并）→ 按协议重新核对全部事实后开工（BASELINE.md 记录）；唯一 open PR #2347（P1）与本目标零文件交集。
- Dedup：`workflow_runtime/*`、`replay/*`、`pi_post_dispatch.py`、`model_authoring.py`、`model-graph.ts` 全部只读；`e2e/helpers/registry.ts` 仅末尾追加 1 行（j62）；package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts（P2 领地）、taskSupply.json/modelBuilder.json、CHANGELOG.md（#2347）、requirements/pyproject/workflows 均未触碰——`git diff --name-only origin/master...HEAD` 禁区正则 0 命中（reviewer 复核）。

## 根因与证据（Problem Evidence）

1. 会话里真实执行成功的工具调用序列无任何固化为可复跑配方的入口：唯一创建路径是 `gis_harness/workflow_promotion.py`（成功 Plan → 晋升），且依赖 SessionPlan 章节行；turn journal（ADR-0268）的成功事实（`tool_succeeded`/`causal_id`/`detail.ref`）无消费方做配方投影。
2. 前端零编排能力：`frontend/package.json` 无 reactflow/@xyflow/dagre/elkjs（rg 0 命中）；`components/sidebar/workflow/` 五个面板全是只读检视（run-inspector/compare-panel/runtime-inspector/lineage-list/recovery-actions）；既有 Workflow（`app/models/project.py:82`，version + WorkflowRevision 不可变修订 + created_from_session 列）没有编辑面。
3. `ProjectService.update_workflow`（project_service.py:725）只有 service 层实现、无 HTTP 出口——前端无法保存对既有 Workflow 的编辑。

## 改动清单（Architecture & Files）

- **编译是「计划不是执行」**：`app/services/workflow_compiler/from_session.py` 读 turn journal **尾窗**（`latest_first=True`，>200 条发 `journal_truncated` warning）取 `tool_succeeded` 序列，参数从 assistant 消息 `tool_calls` JSON 按 `causal_id` 精确配对（journal detail 无参数）；连续同工具同参重复合并；`ref:` 值 → 上游步骤 `input_bindings`（`{step}.output`）+ 依赖边（无 ref 关系不造伪边）；用户原文 → `inputs_schema.properties`（键带 step_id 前缀防跨步覆盖），args_template 保留字面默认（运行语义零改动）；会话绑定键剔除；64 步帽截断即 warning；产物 = 既有 `WorkflowCreate` 面，`WorkflowEngine.validate_dag` + `ProjectService.save_workflow` 落库（version=1 + 首修订同事务）；`workflow_runtime/estimate.py` + `plan_feasibility.evaluate_plan` 只读估验（fail-open，结构化 `estimate.admission.violations`）；幂等：同一会话两次编译步骤指纹（sha256，无时间戳字段）一致。
- **路由**（新文件 `app/api/routes/workflow_compiler.py`，main.py 仅 1 行 import + 1 行 include）：`POST /api/v1/projects/{pid}/workflows/from-session`（守卫链 `get_current_user` + `verify_session_owner` + `get_project_for_write`；EmptyTrace→422、他人 session→404、项目不可写→404、DAG 非法→400）；`GET/PUT /api/v1/projects/{pid}/workflows/{wf_id}`（编辑器加载/保存；PUT 暴露既有 `update_workflow`，图变更自动发布新修订）。
- **前端零新增依赖**：`lib/workflow/types.ts`（判别联合，`: any` 0 命中）+ `workflow-compiler.ts`（API 边界 + 纯函数；**只读 import** `model-graph.ts` 的 `layeredLayout`）；`components/workflow/editor/WorkflowEditorPanel.tsx`：原生 SVG 边 + 绝对定位 HTML 节点，节点 role=button（Tab/方向键/Delete/Enter，端口为兄弟按钮），画布 role="application"+aria-label，参数 schema 驱动表单，连边自动绑定首未绑 arg（edge=数据流为真），删节点级联边与悬空 binding，编译溯源 metadata 保存透传，运行走既有 run-inspector 内嵌 slot；回退开关 `WORKFLOW_EDITOR=0`。
- **入口**：project-tab 工作流工作区新 `editor` 视图 + 详情页「编辑器」按钮；计划卡片「固化为工作流」（`solidifySessionToEditor` → 编译 → store 桥一次性消费打开编辑器，失败显式 alert）。
- **i18n**：新命名空间 `workflowEditor`（zh/en 31 键同构）+ chat/workbench 各 2 键，`messages.ts` 四处登记。
- **新增**：上述文件 + `tests/unit/workflow_compiler/`（25 用例）+ `e2e/journeys/j62-workflow-editor.journey.ts` + ADR-0317 + planning 目录。
- **修改**：`main.py`（2 行）、`use-workflow-workspace.ts`（editor 视图/openEditor/saveEditor/runFromEditor/store 桥）、`project-tab.tsx`、`chat-tab.tsx`、`plan-proposal-card.tsx`（可选 onSolidify props）、`hud-types.ts`/`uiSlice.ts`（workflowEditorRequest）、`messages.ts`、`registry.ts`（**1 行追加**）、OpenAPI 三件套（重生成）、CONTEXT.md（Workflow 条目补「可由会话轨迹编译」）、UBIQUITOUS_LANGUAGE.md（Workflow Orchestration 3 词条）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/workflow_compiler --no-cov -q` → **25 passed**（含链式边/无伪边/失败取消排除/连续重复合并/ref 绑定+字面保留/非本人 404/estimate 结构化失败/幂等指纹/turn 过滤/64 步帽/自引用/尾窗截断/他人项目 404；两遍一致）
- `pnpm exec vitest run components/workflow/editor` → **6 passed**（渲染节点边数/保存载荷/删节点级联+binding 清洗+metadata 透传/固化桥/键盘 Delete/运行路由+内嵌 inspector）
- `pnpm exec playwright test e2e/journeys/j62-workflow-editor.journey.ts --workers=1` → **1 passed ×3**（打开编辑器 → 画布 ≥2 节点 1 边 → PUT 载荷 2 步 → 已保存提示 → pageErrors 空；`J62_MOCK_MEASUREMENTS {"nodes":2,"edges":1,...}`）
- `test/i18n/key-completeness.test.ts` → **10 passed**（workflowEditor zh/en 键集/占位符一致；`workflowEditor` 静态引用 0 缺失）
- `pnpm run lint` / `pnpm run typecheck` → 退出码 **0**（--max-warnings 0；双 tsconfig）
- `pnpm run test:ci --maxWorkers=2` → **连续两遍 exit 0**（758/758 文件，7094 passed + 1 expected fail；第 1 遍暴露 2 个既有负载 flake 用例已按「显式超时、断言语义不变」加固）
- `pnpm run build` → 终验 **exit 0**
- `ruff check app/ tests/` → 退出码 **0**
- `python scripts/gen_api_docs.py` + `generate_endpoint_scope_matrix.py --check` + `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` → **14 passed, 1 skipped**；`pytest tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py` → **13 passed**（快照重生成顺带修复 master 既有漂移：#2344 合并后从未刷新，干净 master 上 compat 测试实测红，已 stash 复现记录）
- `rg -n ": any" frontend/components/workflow/editor frontend/lib/workflow/{workflow-compiler,types}.ts` → **0 命中**
- `git diff --name-only origin/master...HEAD` → 禁区 0 命中；`git diff --check origin/master...HEAD` → 过；`tests/e2e-lanes` registry↔disk 漂移 → **37 passed**
- 回归：`pytest tests/unit/test_workflow_api.py` 4 passed（main.py 接线无回归）；ADR 编号闸 `test_adr_numbers_are_unique` 红为 **master 既有**（0313/0314 各两份，stash 复现；本 ADR-0317 唯一）。
- 截图：`planning/GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR/editor-j62-mock.png`（j62 mock 档运行时截取）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent（与实现者隔离）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×2 / P2 ×9 / P3 ×7
- 逐条清偿（commit `354b94a64`）：`P1-1 journal 头窗→latest_first 尾读+截断 warning`（+2 用例）；`P1-2 连边自动绑定首未绑 arg + removeStep/graphOfDocument 悬空 binding 清洗`（vitest ③ 扩展断言）；P2×9 全清（step_id 前缀 / 404 语义 / turn_ids 帽 / Delete refocus+清 connectFrom / metadata 透传 / 端口兄弟按钮 / 固化失败 alert / 测试缺口 7 用例）；详见 planning/REVIEW.md。
- 附加修复（commit `7095f4c9e`）：**master 既有 i18n 红根因修复**——`task-supply-panel.tsx` 无参 `useT()`（全键语义）传裸键 → 运行时键路径回落 + 守门 4 缺失；改为 `useT('common')`（键已在两语言 catalog），2 处 translateRef 动态引用按守门明示的「登记」路径入 QUOTA 棘轮。未触碰禁区 taskSupply.json。key-completeness 由 master 的 2 failed → 10/10 绿。
- 未清偿项：P3 ×7（保存期间键入被覆盖/桥请求无过期/panel 非懒加载/aria-pressed 语义/双标签 last-write-wins/编辑器加载失败文案/编辑器内运行未端到端）——均有无数据损坏或不可变修订兜底的理由，REVIEW.md 逐条记录，归属后续打磨。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全增量面——3 条新路由 + 1 个新视图 + 1 个可选卡片动作；既有路由/执行语义/晋升路径零改动；OpenAPI 快照 additive 刷新（含 master 既有漂移的诚实回填）。
- 回滚开关：前端 `NEXT_PUBLIC_WORKFLOW_EDITOR=0` 隐藏全部编辑器入口与固化动作；整体回退 = revert 3 个 commit（后端路由文件是自包含的，main.py 仅 2 行接线）。
- 残余风险：重复「固化」会生成多份草稿行（可删，不做隐式按指纹合并——ADR-0317 明示）；编辑器双标签并发保存 last-write-wins（不可变修订兜底可回滚）；journey mock 档依赖 stub 端点形状（real 档未覆盖，与既有 22 条 journey 同口径）。

## Out of Scope

- 定时触发 / Webhook / 跨项目共享 Workflow（任务书明令不做）。
- workflow_runtime 执行语义任何改动、第二套调度器、Plan→Workflow 晋升路径改动。
- package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts（P2）；CHANGELOG.md 与 workflows（#2347/P1）；taskSupply.json/modelBuilder.json；`components/table/**`。
- 既有 *.journey 的 real 档覆盖、编辑器 undo/redo 栈（P3 打磨项）。

## 与并行工作的重叠记录（任务书要求）

- **#2344（已合并）**：`e2e/helpers/registry.ts` 本 PR 仅末尾追加 1 行 j62（其 j55 行原样保留）；`frontend/lib/workflow/model-graph.ts` 只读 import `layeredLayout`，文件零修改。
- **#2347（open，P1）**：零文件交集（其占 workflows/CHANGELOG/部分 ADR/gis-harness.md；本 PR 的 ADR-0317/CONTEXT/UBQ 不在其列）；rebase 后已确认。
- **OpenAPI 快照**：重生成包含 master 既有漂移回填（#2344 的 model-authoring schema 从未入快照）——非本目标引入的变更，compat 测试在干净 master 上实测红（stash 复现），本 PR 使其转绿。
