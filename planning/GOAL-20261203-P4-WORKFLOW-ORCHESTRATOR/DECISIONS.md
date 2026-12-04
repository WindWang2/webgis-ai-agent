# DECISIONS — P4 Workflow Orchestrator

依据：两份只读审计（2026-12-04，基线 ca20baee6）。全部为**实现决策**，只影响本目标新增文件。

## D1 基线前移
master bf00e4a10 → ca20baee6：#2343/#2344/#2314/#2345/#2346 已合并、唯一 open PR 为 #2347（P1，与本目标零文件交集）。分支更名 `zcode/p4-workflow-orchestrator-20261204-ca20baee`；规划目录名不变。ADR-0317 在新基线仍空闲（最大 0316）。

## D2 编译产物 = 既有 `WorkflowCreate` 面
不发明第二格式。`app/services/workflow_compiler/from_session.py` 产出 `WorkflowGraphSpec/WorkflowStepSpec/WorkflowCreate`（app/schemas/project_schema.py:81-124），纪律对齐既有晋升器 `gis_harness/workflow_promotion.py`：`_MAX_STEPS=64` 截断即诚实 warning；会话绑定键（bound_ref/status/resolved_tool/resolved_algorithm）不进 args_template。

## D3 轨迹源 = turn journal（成功权威）+ assistant 消息 tool_calls（参数权威）
- 成功序列：`TurnEventLedger().list_events(session_id, kinds=["tool_started","tool_succeeded","tool_failed"])`（ledger.py:122，因果序）；成功 = `kind=="tool_succeeded"`，失败/取消自然排除；`causal_id`=tool_call_id，`detail.tool`/`detail.ref`（harness_kernel/runtime.py:1117 发射点）。
- 参数：journal detail **无 args**（审计确认的缺口）→ 从 `Message`（role=assistant，tool_calls JSON：`[{id, function:{name, arguments}}]`，db_model.py:243）按 `id==causal_id` 精确配对；arguments 为 JSON 字符串，解析失败该调用降级为空 args + warning。
- `turn_ids` 过滤事件 turn_id；不传 = 全会话。

## D4 参数模板化规则（确定性）
1. 值以 `ref:` 开头且能在更早成功调用的 `detail.ref` 中找到产出者 → `input_bindings[arg]=f"{upstream_step_id}.output"`（engine 既有消费路径 workflow_engine.py:926-928）+ 依赖边；
2. `ref:` 值找不到上游 → 保留字面 + warning `unbound_ref`；
3. 字符串值含空白/CJK 或长度>64（用户原文启发式）→ 记入 `inputs_schema.properties[key]={type:string,default:值}` 命名输入参数；args_template 保留字面默认（运行语义零改动，编辑器按 schema 渲染可编辑字段）；
4. 其余 → 字面默认值。
测试用例 ⑤ 只依赖规则 1/4，启发式仅影响 inputs_schema 投影。

## D5 依赖边只按 ref 流
有 ref 消费关系才有边；无 ref 关系的步骤保持独立节点（不造伪边），调用顺序由 steps 列表序承载。

## D6 路由挂载与守卫
新文件 `app/api/routes/workflow_compiler.py`，`APIRouter(prefix="/projects/{project_id}/workflows", tags=["workflow-compiler"])`：
- `POST /from-session` → `/api/v1/projects/{pid}/workflows/from-session`。守卫：`get_current_user`（写面，对齐 run_workflow）+ `verify_session_owner`（编程式，auth_history_bridge.py:33，session 在 body 里故不走 Depends 路径参数形态）+ 落库经 `ProjectService.save_workflow`（内部 get_project_for_write，404 Project not found）。
- `PUT /{workflow_id}` → 编辑器保存。审计确认 **不存在** 既有更新 HTTP 路由（`ProjectService.update_workflow` 仅 service 层）→ 在本文件暴露它（图变更自动发布新修订，INV-REV2 语义不动）。这是对 prompt「保存（既有更新路由）」与现实差距的最小弥合。
- main.py 只加 1 行 import + 1 行 include_router。

## D7 估验 = estimate.py + plan_feasibility（只读消费）
- 每步 `resource_estimate_for_workflow_node({"node_id","kind":"transform","capability",...})`（estimate.py:204，纯同步零 IO）；
- 整图 `plan_feasibility.evaluate_plan(dag, max_parallel=1, limits=workflow_plan_limits())` → `to_bounded_dict()` 进响应 `estimate.admission`；
- 估验异常 fail-open（driver.py:722 先例）：warning `estimate_failed`，不阻断草稿返回。校验失败逐条 = admission.violations + estimate.nodes 摘要。

## D8 草稿 = 版本 1、已持久化
prompt 要求草稿可打开/编辑/保存/运行 → 编译即落库（save_workflow 恒建新行 version=1 + 首修订），`created_from_session=session_id`，graph_spec.metadata 标 `compilation={source:"session_trace", draft:true}`（不含时间戳，保幂等指纹）。重复点击「固化」会生成多份草稿——v1 接受，编辑器删除即可（不引入按指纹去重的隐式合并语义）。

## D9 前端：零依赖画布仿 model-builder 范式
- `frontend/components/workflow/editor/WorkflowEditorPanel.tsx`：SVG 边 + 绝对定位 HTML 节点，结构与 a11y 契约仿审过的 `components/model-builder/model-canvas.tsx`（role=button/aria-label/Tab/方向键/Delete/memo 化），代码独立不共享 import。
- 布局只读复用 `model-graph.ts` 的 `layeredLayout/findFreeSpot`（经适配器把 WorkflowDraft 步骤映射为其输入形状；`model-graph.ts` 文件零修改）。
- 挂载：project-tab 工作流工作区新增 `view="editor"` 分支（run/compare 同款），非新 nav-rail 顶层标签——避免动 nav-rail/hud-types/MODE_TABS/context-panel 五文件链。
- 「固化为工作流」动作：挂在 plan-proposal-card 动作行（CONTEXT：Workflow 可由成功 Plan 创建；卡片处于会话上下文）。调用 WP1 接口 → 成功后切到 project 工作流编辑器视图载入新草稿。
- i18n：`workflowEditor.json` zh/en 同键集；`lib/i18n/messages.ts` 三处登记；`t()` 一律字面量键（key-refs 静态扫描）。
- e2e：journey 编号待查（prompt 写 j56，但 j55/j61 已被占——若 j56 冲突则顺延到首个空闲号并在 LEDGER 记录）；registry 末尾追加 1 行 `{id, file, title, smoke:true, modes:["mock"], owner:"p4-workflow-orchestrator"}`。

## D10 测试布局
- 后端：`tests/unit/workflow_compiler/`——纯函数用例（①②③④⑤⑧）不碰 DB；路由用例（⑥⑦）仿 `tests/unit/test_workflow_api.py`（TestClient + User merge fixture）；journal/Message 行直插隔离测试 DB。
- 前端：vitest 仿 runtime-inspector.test.tsx（注入 fetcher + defaultTranslator 断言）；Playwright 仿 j55 mock 档（bootstrapMock + page.route stub 编译/保存端点）。
