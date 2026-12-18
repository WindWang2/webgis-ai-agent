# PLAN — P3 Python 执行工作台 v2（九个工作包）

迭代纪律：每轮单一改动 → 亲自验证 → LEDGER 记账；构建节流（中间只跑定向命令，全量 typecheck/lint/test:ci/build 各 1 次仅收尾）。

## WP1 异步作业执行
- **选型（DECISIONS D1）**：`python_exec_runs` 新增 `queued` 状态（CHECK 重建）+ `mode` 列（`sync|async`，默认 sync）；执行器 = 进程内 asyncio 派发（新模块 `app/services/python_exec/executor.py`），同一执行体 `run_python_in_session`；会话 FIFO 按 `(created_at, id)` 提交序串行。**不引入 Celery**：无 Redis 时 eager 同步直调（违背立即返回）、沙箱会话锁是 per-event-loop（跨进程串行化失效）、取消需亚秒信号。durable 语义 = 运行行即事实源（queued→running→终态），重启后 stale queued 行在下次异步提交时清扫收敛为 failed（typed `PYTHON_RUN_EXECUTOR_LOST`）。
- POST `/runs?mode=async`：校验同 sync → 行落 `queued` → 派发 → 立即返回 `PythonRunAcceptedResponse`（run_id/status=queued/queue_position）；同会话排队帽 8（超出 typed 409 `PYTHON_QUEUE_FULL`）。同步模式原样保留（默认）。
- 轮询：既有 GET `/runs/{run_id}`（detail）。不新增事件流。

## WP2 可中断取消
- runner：`run_python_in_session(..., cancel_event: Optional[asyncio.Event])`；cancel_task 进主 wait 集合；触发 → `_kill_process_tree`（返回 bool reaped）→ drain（未排空则 stdout_truncated=True）→ caps 部分输出 → `PythonExecOutcome(cancelled=True, error_code=PYTHON_RUN_CANCELLED|PYTHON_RUN_CANCEL_UNREAPED)`。`asyncio.CancelledError` 路径不变。
- runs.py：进程内注册表 `_ACTIVE: dict[run_id, CancelHandle]`（event + loop）；cancel 端点：queued 行 → 直接条件收口 cancelled；注册表命中 → set event → 有界等待（6s）行落 cancelled（保留输出摘要）→ 超时回退 DB 条件收口 + typed 披露；未命中（跨进程/已结束）→ 既有尽力而为语义 + typed message。

## WP3 Notebook 导入导出
- 新模块 `app/services/python_exec/notebook.py`：import（nbformat 4 JSON 解析；code → code 单元格；markdown/raw → note 说明块；outputs 忽略 + 提示计数；上限：文件 2 MiB / 单元 200，typed `NOTEBOOK_TOO_LARGE|NOTEBOOK_TOO_MANY_CELLS|NOTEBOOK_MALFORMED`）；export（合法 nbformat 4.5：code 单元带 execution_count=null + outputs:[] 占位；note → markdown 单元）；往返纯函数 `roundtrip_code_sequence` 稳定。
- 端点：POST `…/python/notebook/import`、POST `…/python/notebook/export`（session:write scope；require_owned_session）。

## WP4 变量与依赖
- `_sandbox_entry.py`：exec_spec opt-in `collect_state` → finally 内省 `module_globals`（**绝不调用用户代码**：只用 type 名 + 安全 getsizeof/len，try/except 逐条吞错，JSON-safe，≤200 变量）+ `sys.modules` 差集第三方包（`sys.stdlib_module_names` 排除 + importlib.metadata 版本，≤100）→ `meta_payload["state"]`。隔离语义零改动（同一 -I -B 子进程、同一 env 白名单、同一 rlimit）。
- runner：透传 `meta.get("state")` → `PythonExecOutcome.state`；编排层 AST 收集 declared_imports → `missing_packages = declared_thirdparty − imported`；落 `python_exec_runs.state` JSON。
- 端点：GET `…/python/runs/{run_id}/state`（变量名/类型/大小摘要 + 包清单 + missing；**不返回对象本体**）。前端「变量」「依赖」两个只读面板；缺失包显示「运行环境不支持」。

## WP5 整条流另存为工作流
- 新模块 `app/services/python_exec/to_workflow.py`：单元格序 → `WorkflowStepSpec` 列表（tool=execute_python，args_template.code 字面默认，代码=用户原文 → `inputs_schema.properties["step_N.code"]`，复用 from_session 口径）；数据依赖 = ast 提取每格 assigned names / loaded names，j 引用 i（取最近 i）的赋值 → `dependencies=[step_i]` + `input_roles[var]="step_i.output"` 绑定元数据（运行期 input_bindings 保持为空，避免未知工具参数）；`WorkflowEngine.validate_dag` + `ProjectService.save_workflow`。
- 端点：POST `…/python/workflow`（body: project_id, name?, cells）；响应 {workflow_id, steps, warnings}。
- 前端：头部按钮 → 调端点 → 复用 `solidifySessionToEditor` 的 store 桥（setActiveProjectId + setActiveLeftTab('project') + setWorkflowEditorRequest）打开编辑器。

## WP6 运行历史增强
- GET `/runs` 加 `status` / `since` / `until` 过滤参数（服务层 WHERE）；前端历史区加状态过滤下拉 + 时间过滤；历史行「只读重开」= 展开详情只读视图（已有展开详情，补 run result 只读回放面板）。

## WP7 旅程
- j82-python-async-cancel（mock：async POST 立即返回 → 轮询 detail → cancel 另一运行 → cancelled 态）；j83-python-notebook-to-workflow（export → import 序列一致 → 另存为工作流 → 编辑器显示步骤与依赖边）；registry.ts 末尾追加 2 行。

## WP8 测试
- 后端 tests/unit/python_exec 新文件：test_runs_async.py（≥8）、test_runs_interrupt.py（≥6）、test_notebook_roundtrip.py（≥8）、test_run_state.py（≥4）、test_to_workflow.py（≥5）、test_runs_guard_limits.py（≥3）→ ≥34。
- 前端 vitest：workbench.test.tsx 扩展 ≥14 用例（notebook 导入导出、变量/依赖面板、异步轮询、历史过滤、另存工作流、说明块）。

## WP9 文档
- docs/adr/0348-python-workbench-v2.md（Status: 已实现 收尾时改）；docs/user-guide/python-workbench.{md,en.md} 更新；UBIQUITOUS_LANGUAGE.md 补「异步运行 / 中断取消 / 说明块」；CONTEXT.md Python 段更新。

## 收尾验收
见目标 Oracle 清单；关键验证（pytest 新增子集、ruff、typecheck）跑两遍。
