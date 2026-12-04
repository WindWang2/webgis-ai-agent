# ADR-0317：WebGIS 可视化工作流编排器（会话轨迹 → Workflow 草稿 → 可编辑 DAG）

日期：2026-12-04 · 状态：已实现

## 背景

Workflow 领域模型（版本化 DAG 配方 + 不可变修订 + WorkflowRun）与 workflow_runtime 运行时早已存在，但唯一创建路径是「成功 Plan → 晋升」（`gis_harness/workflow_promotion.py`），且前端只有只读检视面板（run-inspector / compare-panel / runtime-inspector）。会话里真实执行成功的工具调用序列没有任何入口能被固化为可复跑的配方，也没有画布能编辑既有 Workflow。前端同时被约束为零新增依赖（package.json/pnpm-lock 归并行波次 P2 所有）。

## 决策

1. **复用 workflow_runtime，不建第二调度器**。编译器（`app/services/workflow_compiler/from_session.py`）只做「计划不是执行」的投影：读取 turn journal（ADR-0268）的 `tool_succeeded` 事实作为成功权威，参数从 assistant 消息 `tool_calls` JSON 按 `causal_id` 精确配对（journal detail 不含参数）；估验复用 `workflow_runtime/estimate.py` + `plan_feasibility.py`（纯函数、fail-open）。`workflow_runtime/{service,registry,estimate}.py`、`replay/*`、`pi_post_dispatch.py` 零改动。
2. **产物是既有 WorkflowCreate 面**。不发明第二格式：`WorkflowGraphSpec/WorkflowStepSpec`（step/args_template/input_bindings/dependencies/capability）+ `created_from_session`，经 `WorkflowEngine.validate_dag` + `ProjectService.save_workflow` 落库（version=1 + 首修订同事务）。会话绑定键（bound_ref/status/resolved_tool/resolved_algorithm）不进配方；`ref:` 参数值 → 上游步骤输出的 input_bindings + 依赖边，无 ref 关系的步骤保持独立节点（不造伪边）；用户原文 → inputs_schema.properties 命名输入参数（args_template 保留字面默认，运行语义零改动）。
3. **草稿需用户确认后才可运行**。编译即落库 draft（metadata.compilation.draft=true，无时间戳字段保幂等指纹），但运行仍走既有 WorkflowRun 创建路由；编辑器保存走既有 `ProjectService.update_workflow`（图变更自动发布新修订，INV-REV2），历史上不可变修订保证可回放。
4. **前端零新增依赖**。画布 = 原生 SVG（边）+ 绝对定位 HTML（节点），a11y 契约仿仓库审过的 `components/model-builder/model-canvas.tsx`（role=button/aria-label/Tab/方向键/Delete/Enter，画布 role="application"）；布局只读复用 `lib/workflow/model-graph.ts` 的纯函数 `layeredLayout`（该文件零修改）；入口挂既有 project-tab 工作流工作区新 `editor` 视图 + 会话计划卡片「固化为工作流」动作（编译成功经 store 桥一次性消费打开编辑器）。运行后既有 run-inspector 以 slot 内嵌同面板。
5. **回退开关**：`WORKFLOW_EDITOR=0`（前端读 `NEXT_PUBLIC_WORKFLOW_EDITOR`）隐藏全部编辑器入口与固化动作；后端路由不单独设开关（未编译即无副作用，路由本身只读会话 + 落库草稿）。

## 边界

- 不改 workflow_runtime 执行语义；不改 Plan→Workflow 既有晋升路径；不实现定时触发/Webhook/跨项目共享。
- 前端不新增任何 npm 依赖；不改 package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts。
- OpenAPI 面：新增 `POST /api/v1/projects/{pid}/workflows/from-session`、`GET/PUT /api/v1/projects/{pid}/workflows/{wf_id}`（PUT 暴露既有 update_workflow service，此前无 HTTP 出口）。

## 兼容与回滚

新增路由与组件均为增量面；删除 `workflow_compiler` 路由文件 + main.py 两行 + 前端编辑器目录/入口行即可整体回退。`WORKFLOW_EDITOR=0` 提供不回滚代码的运行时关闭。幂等性：同一会话两次编译产出相同步骤指纹（sha256，不含时间戳/元数据）；重复固化会生成多份草稿行（可删），不做隐式按指纹合并。

## 验证

- `pytest tests/unit/workflow_compiler` 18 用例（链式边/无伪边/排除失败取消/连续重复合并/ref 绑定+字面保留/非本人会话 404/estimate 结构化失败/幂等指纹/turn 过滤/会话绑定键剔除）。
- 编辑器 vitest 6 旅程（渲染节点边数/保存载荷/删节点级联/固化动作桥/键盘 Delete/运行路由+内嵌 inspector）。
- Playwright 冒烟 j62（mock 档）：打开编辑器 → ≥2 节点 → 保存成功提示，两遍通过。
- `workflowEditor` 命名空间 zh/en 同键集；`t()` 静态引用零缺失；编辑器代码 `: any` 零命中。
- `pnpm run lint` / `typecheck` / `test:ci`（两遍）/ `build` 全过；`ruff check app/ tests/` 过；OpenAPI 三件套（api-docs.md、endpoint-scope-matrix.csv、openapi.json 快照）重生成且 drift 测试过。
