# ADR-0348：Python 执行工作台 v2（异步作业执行 + 可中断取消 + Notebook 携带 + 状态面板 + 整条流另存为工作流）

**Date:** 2026-12-17（基线 2026-12-16）
**Status:** 已实现
**Branch:** `zcode/p3-python-workbench-v2-20261217-b828b3f9`
**Baselines:** origin/master `b828b3f90` · ADR-0345（工作台 v1）· 既有沙箱面（`app/services/python_exec/*`）

## Context

工作台 v1（#2457 / ADR-0345）把 Agent 工具形态的 Python 执行能力产品化为
HTTP + 可视化单元格工作台，但留下两个明确残余风险：

1. **同步执行模型下单会话并发 POST 排队等 workspace lock**：POST 一直挂到
   终态，无法先受理再查询；沙箱会话锁是 per-event-loop `asyncio.Lock`，
   同进程内串行、跨进程不共享。
2. **cancel 对已开跑进程不可中断**：v1 只把 `running` 行标 `cancelled`，
   进程继续跑到自然结束（typed 409 诚实披露了「无法取消终态」，但没有
   真正中断在途进程）。

同时，工作台还缺少「可携带」（Notebook 导入导出）、「可检查」（运行后
变量与第三方依赖）、「可编排」（整条单元格流另存为工作流）三个产品面。

## Decision

### 1. 异步作业执行（WP1）：`python_exec_runs` 行 + 进程内执行器

**同步模式保留且为默认**：`POST /api/v1/sessions/{session_id}/python/runs`
无 query 或 `mode=sync` 时行为与 v1 一致（等待终态，沙箱上限 120s）。

**异步模式**：同一 POST 带 `?mode=async` 时：

1. 校验请求（与 Agent 工具 `execute_python` 同口径）后，运行行落
   `status='queued', mode='async'`；会话提交临界区锁保证并发 POST 的
   post-commit enqueue 顺序与提交序一致；
2. 载荷进入 `app/services/python_exec/executor.py` 的**会话 FIFO 单消费者**
   （同一会话按 `(created_at, id)` 提交序串行执行；排队帽 8，超出 typed
   409 `PYTHON_QUEUE_FULL`）；
3. POST **立即返回** `{run_id, status:"queued", mode:"async", queue_position}`；
4. 前端口径 = 轮询既有 `GET …/python/runs/{run_id}`（状态经行事实源投影）；
5. 执行体认领行（条件 `queued → running`）后仍转发既有
   `runner.run_python_in_session` —— 沙箱、资源上限、产物登记**零改动**，
   不另建第二执行面。

**为何不接 Celery durable job**：仓内 durable job = Celery + `analysis_tasks`
状态机（`app/services/jobs/`）。审计后弃用，理由：

- 无 Redis 部署/测试环境 `task_always_eager=True`（task_queue.py:81），
  `send_task` 在请求线程内同步直调 handler，异步 POST 退化为同步；
- 沙箱会话锁是 per-event-loop `asyncio.Lock`（workspace.py:65-78），Celery
  worker 每任务 `asyncio.run` 起新 loop 会让锁失效，跨进程串行需另建
  DB 抢占协议 —— 恰是「第二套调度器」；
- Celery 取消走 2.5s DB 轮询看门狗，无法满足「已开跑进程在中断上限内落
  cancelled」的验收。

`python_exec_runs` 行本身即 durable 事实源；进程重启后丢失内存载荷的
`queued` / `running` 行由 `sweep_stale_runs` 按租约在读/列表/提交路径收敛为
failed（typed `PYTHON_RUN_EXECUTOR_LOST`，不冒充可执行）。队列、认领中、
活跃执行三类 run_id 在清扫白名单，避免 popleft→claim 间隙误杀。多进程/
多实例部署下串行与取消为尽力而为（与 v1 cancel 同边界），由下文 typed 披露。

### 2. 可中断取消（WP2）：取消事件 → 杀进程树 → 保留部分输出

`runner.run_python_in_session(..., cancel_event: Optional[asyncio.Event])`
新增可选取消令牌（不破坏 Agent 工具契约）：

- `_run_python_locked` 主等待集合加入 `cancel_event.wait()` task；置位即
  进入取消分支（亚秒信号，不经 DB 轮询）；
- 分支复用 timed_out 模板：`_kill_process_tree`（POSIX `killpg(SIGKILL)` +
  Linux 全线程 `/proc` 后代快照/逐个补杀/复核（覆盖工作线程 `setsid`
  逃逸；best-effort containment，不冒充 cgroup 强隔离）；Windows Job Object +
  `taskkill /F /T`）→ drain 管道 → 读取已填充的
  `stdout_cap/stderr_cap` → 返回 `PythonExecOutcome(cancelled=True)`；
- `_kill_process_tree` 返回 `reaped: bool`：kill 后 `proc.wait()` 超时且
  `returncode is None` = 不可回收边界 → typed `PYTHON_RUN_CANCEL_UNREAPED`
  （不冒充「已终止」）；
- drain 未排空时 `stdout_truncated=True`（诚实披露部分输出可能缺尾部）；
- SIGKILL 下沙箱入口 finally 不执行，取消 outcome 硬编码 `exit_code=-1`
  + 自拟公开错误，**不走 meta 驱动路径**（不透出 `returncode=-9`）；
- 部分 stdout/stderr 经既有 `_sanitize_stream_text` 脱敏后落运行行
  `stdout_summary/stderr_summary`；终态收口仍是原子条件更新
  `WHERE status='running'`（cancel 先到 = cancel 赢）。

`cancel_run` 三路语义：

| 行状态 / 注册表 | 行为 |
|---|---|
| `queued` | 直接条件收口 `cancelled`（进程未启动） |
| `running` + 本进程注册表命中 | set event → 有界等待 `CANCEL_REAP_WAIT_S=6.0` 行收口；超时回退 DB 条件收口 + typed `cancelled_fallback` |
| `running` + 注册表未命中（跨进程） | 尽力而为 DB 收口 + typed `cancelled_best_effort`（执行进程可能继续到自然结束） |
| 终态 | typed 409 |

### 3. Notebook 导入导出（WP3）

`app/services/python_exec/notebook.py` 纯函数映射层：

- 导入 nbformat JSON：`code` 单元 → 工作台 code 单元格；`markdown` / `raw`
  → **说明块（note）**；`outputs` 忽略并计数提示；未知单元类型按 raw
  兜底（诚实降级，不静默丢弃）；
- 导出合法 nbformat 4.5：code 单元 `execution_count=null, outputs=[]` 占位
  （工作台输出由运行产生，导出不伪造）；note → markdown 单元；
- `source` 字段接受字符串或行数组；导出用 `splitlines(keepends=True)` 保
  留换行，导入 → 导出 → 再导入代码序列一致；
- 上限：文件 **2 MiB** / 单元数 **200**；typed `NOTEBOOK_TOO_LARGE` /
  `NOTEBOOK_TOO_MANY_CELLS`，形状错误 `NOTEBOOK_MALFORMED`。

### 4. 变量与依赖检查（WP4）

`_sandbox_entry.py` 增加 **opt-in `collect_state`**：

- 仍在同一隔离子进程（`-I -B`、env 白名单、POSIX rlimit / Win32 Job Object
  全部不变）内，于既有 finally 内省 `module_globals`；
- **绝不调用用户代码**：不 `repr`/`str`，不对未知对象 `len()`；只记录
  名称 / 类型名 / 安全 `sys.getsizeof` 与已知内置容器长度，逐条 try/except
  吞错，JSON-safe，200 变量帽；
- 第三方包 = `sys.modules` 差集 − `sys.stdlib_module_names`（100 包帽，
  `importlib.metadata` 版本可得则记录）；
- 经既有 `meta_out.json` 通道新增可选 `state` 键（隔离语义零改动）；
- 编排层 AST 提取 `declared_imports`；`missing_packages` **只以运行期
  `ModuleNotFoundError` 的真实失败为准**（不做环境猜测，避免把工作区本地
  模块误判为缺失第三方包）。

`GET …/python/runs/{run_id}/state` 只返回名称 / 类型 / 大小摘要与包清单，
**不返回对象本体**；`available=False` 表示沙箱内省缺席（cancelled/timeout/
未收集），诚实降级。前端「变量」「依赖」两个只读面板；缺失包标注
「运行环境不支持」。本波**不提供包安装接口**。

### 5. 整条单元格流另存为工作流（WP5）

`app/services/python_exec/to_workflow.py` 复用
`workflow_compiler.from_session` 的投影纪律（只读消费，不发明第二格式）：

- 按单元格顺序生成 `WorkflowStepSpec`（tool=`execute_python`，capability=
  `python_code_execution`）；note 不生成步骤；
- 用户原文代码 → `args_template.code` 字面默认 + 同名登记进
  `inputs_schema.properties["{step_id}.code"]`；
- 数据依赖 = AST 提取每格 assigned / loaded 名字：后格引用最近上游格的
  赋值 → `dependencies=[step_{i}]`；变量→上游输出的绑定语义记录在
  `input_roles` 元数据（运行期 `input_bindings` 会展开成工具参数，
  execute_python 不接受未知参数，故保持为空 —— review P1-10）；
- 步数帽 64（超限 typed `WORKFLOW_TOO_MANY_STEPS` 拒绝，不静默截断）；
  `WorkflowEngine.validate_dag` +
  `ProjectService.save_workflow` 落 `workflows` 表（version=1）；
- `POST …/python/workflow` 返回 `{workflow_id, steps, warnings}`；前端复用
  `solidifySessionToEditor` 的 store 桥
  （`setActiveProjectId` + `setActiveLeftTab('project')` +
  `setWorkflowEditorRequest`）打开工作流编辑器。

### 6. 运行历史增强（WP6）

`GET …/python/runs` 新增 `status`（逗号分隔闭词表子集）与
`since` / `until`（created_at 边界）过滤；历史行支持 **只读重开**
（详情 + outputs 产物清单投影，不重跑）。

### 7. 迁移与鉴权

- 迁移 **0123**（`0123_python_workbench_v2`，down=
  `0122_ramp_editor_approval_countersign`，`migrations/.alloc.json` 已领号）：
  `python_exec_runs` 加 `mode` / `state` / `result_data` / `result_images` /
  `lease_until` 列；CHECK 重建加入 `queued`；
  Boolean 列纪律不变（无新增 Boolean 列）。
- 新增 mutating 端点（notebook import/export、workflow 另存）与既有
  async/cancel 全部 `require_owned_session`；`PUBLIC_MUTATING_ALLOWLIST`
  **零新增**。

## Consequences

- 异步 POST 不再挂到终态；同会话 FIFO + 沙箱锁双保险串行；运行历史是
  唯一事实源，前端口径统一轮询。
- 取消成为真中断（部分输出保留 + 回收边界 typed 披露），但多实例部署仍需
  运维约束（单实例或显式路由）—— 本波不新建分布式抢占/调度器。
- Notebook 让工作流可携带；状态面板让运行结果可检查（但严格不泄漏对象本体）。
- 单元格流可提升为可编辑工作流；依赖推导是保守 AST 近似（动态 `globals()`、
  `eval` 等不可静态捕获），不冒充完整数据血缘。变量绑定语义记录在
  `input_roles` 元数据，运行期工具参数保持合法；既有 `execute_python` 运行时
  不做跨步骤变量注入（本波不改工具契约），需要共享数据时仍应通过工作区
  文件 / 会话 ref 传递。

## Boundaries

- 不提供包安装接口；
- 不做交互式内核常驻（每次运行仍是全新沙箱子进程）；
- 不做协作编辑；
- 不改沙箱入口的隔离语义、不改 `python_tools.py` 工具契约；
- `/proc` 进程树复核是 best-effort，不构成 cgroup/pid namespace 强隔离；
  快照后 double-fork 等 containment 逃逸仍以 typed `PYTHON_RUN_CANCEL_UNREAPED`
  披露（检测到时），强隔离留待基础设施层；
- `workflow_compiler/**`、`workflow_runtime/**`、
  `frontend/components/workflow/editor/**` 只读消费；
- 不新增前端依赖；不合并 PR、不等线上 CI。
