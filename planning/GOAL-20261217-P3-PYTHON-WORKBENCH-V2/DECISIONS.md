# DECISIONS — P3 Python 执行工作台 v2

## D1 异步执行器：进程内 asyncio 派发，不引入 Celery（2026-12-17）
目标原文「执行交给既有 durable job 机制（不新建第二套调度器）」。仓内 durable job = Celery + `analysis_tasks` 行（app/services/jobs/）。审计实测后弃 Celery，理由三条：
1. **eager 退化**：无 Redis 部署/测试环境 `task_always_eager=True`（task_queue.py:81），`send_task` 在请求线程内同步直调 handler —— POST 无法「立即返回 run_id」，异步模式退化为同步。
2. **串行化语义**：沙箱会话锁是 per-event-loop `asyncio.Lock`（workspace.py:65-78），Celery worker 里 `asyncio.run` 每任务起新 loop → 锁失效，跨进程串行化需另建 DB 抢占协议 —— 恰是「第二套调度器」。
3. **取消延迟**：Celery 取消走 DB 轮询看门狗 2.5s（worker.py:57）；验收要求取消在中断上限内落 cancelled（贴耗时），进程内 event 信号是亚秒级。
**落地**：`python_exec_runs` 行本身即 durable 事实源（新增 `queued` 态 + `mode` 列）；执行器（executor.py）= 会话 FIFO 派发 + 提交锁 + 租约清扫 stale queued/running 行；与 plan_mode.py:1206 / subagent.py:454 既有「进程内注册表 + DB 行」架构同款（单进程部署是仓内既定事实）。多进程部署下取消/串行化为尽力而为 + typed 披露（与 v1 cancel 同边界），ADR-0348 记录。

## D2 queued 进状态闭词表
CHECK 重建（g5201_turn_attempts.py:55-57 batch_alter_table 先例）：`running/succeeded/failed/cancelled/timeout` + `queued`。queued 不是终态；cancel 对 queued 行 = 直接条件收口 cancelled（进程未启动，无中断问题）。

## D3 取消语义（WP2）
- 注册表命中（同进程执行中）：cancel → event set → runner 杀进程树（`_kill_process_tree` 返回 reaped bool）→ drain → 部分 stdout 入库 → 行落 cancelled；cancel 端点有界等待 6s 后回退 DB 条件收口。
- 未回收边界：reaped=False → `error_code=PYTHON_RUN_CANCEL_UNREAPED`（typed 披露，诚实不冒充已回收）。
- 与既有「cancel 先到 = cancel 赢」条件收口语义一致（runner cancelled outcome 经 `WHERE status='running'` 条件更新落库）。

## D4 运行状态内省（WP4）不触碰隔离语义
`_sandbox_entry.py` 增加 opt-in `collect_state`：同一隔离子进程内的 exec 后内省 `module_globals`（type 名 + 安全 getsizeof/len，禁 repr/str —— 避免执行用户 `__repr__`）+ `sys.modules` 差集。子进程模型 / env 白名单 / rlimit / -I -B 零改动。meta_out 通道不变（新增可选键）。缺失包判定 = AST declared_imports（编排层） − 成功导入第三方包 → 前端标「运行环境不支持」；本波不提供安装接口。

## D5 整条流另存（WP5）的依赖推导口径
复用 from_session 投影纪律（不发明第二格式）：步骤 = WorkflowStepSpec（args_template 字面默认；用户原文代码 → inputs_schema.properties["{step_N}.code"]）；数据依赖 = ast assigned/loaded 名字分析（j 引用 i 的赋值 → dependencies + input_roles[var]="step_i.output" 绑定元数据（运行期 input_bindings 保持为空）），无依赖不造伪边（from_session:204-206 unbound_ref 同精神）；DAG 校验 + save_workflow 落 workflows 表。需要 project_id（工作流是项目资产）—— 前端经 store 桥（workflow-compiler.ts:271-284 solidifySessionToEditor 同款）带当前项目打开编辑器。

## D6 Notebook 映射规则（WP3）
code 单元 → 工作台 code 单元格；markdown/raw → note 说明块（不执行，runAll 跳过）；outputs 忽略并提示条数；导出 code 单元 execution_count=null + outputs:[] 占位（合法 nbformat 4.5）；note → markdown 单元。上限 2 MiB / 200 单元 typed 拒绝。

## D7 新端点鉴权
全部新 mutating 端点（async run 走既有 POST、notebook import/export、workflow 另存、cancel 既有）带 `require_owned_session`；PUBLIC_MUTATING_ALLOWLIST 零新增。
