# PR: feat(p3): Python 执行工作台 v2——异步作业执行与可中断取消 + Notebook 导入导出 + 变量与依赖面板 + 整条流另存为工作流（ADR-0348）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261217-P3-PYTHON-WORKBENCH-V2 任务书（Python 执行工作台 v2，九工作包）。
- Baseline：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-16，执行时实测；与任务书快照比对结论：无漂移）。
- Dedup：与 open PR #2462（qa-openapi 场景）文件面零交集；P1/P2/P4/P5/P6 占用面未触碰（官方派生刷新产物除外，与 ADR-0345 先例同口径）；`workflow_compiler/**`、`workflow_runtime/**`、`frontend/components/workflow/editor/**` 只读消费。

## 根因与证据（Problem Evidence）

1. v1 同步 POST 挂到终态，单会话并发排队等 workspace lock（ADR-0345 PR_BODY 残余风险①）；`runner.py` 的会话锁是 per-event-loop `asyncio.Lock`，Celery eager 模式会退化为同步。
2. v1 cancel 只翻 DB 行，已开跑进程继续运行（ADR-0345 PR_BODY 残余风险②）；`runs.py::cancel_run` 无法向子进程投递信号。
3. 工作台缺少 Notebook 携带、运行后变量/依赖检查、整条单元格流提升为工作流的产品面。

## 改动清单（Architecture & Files）

- **WP1 异步作业执行**：`POST /python/runs?mode=async` 立即返回 run_id；`python_exec_runs` 新增 `queued` 态 + `mode` 列；`executor.py` 会话 FIFO 单消费者（排队帽 8）；同步模式保留且默认。执行体仍转发既有 `run_python_in_session`，不另建沙箱。
- **WP2 可中断取消**：runner 新增 `cancel_event`，主等待集合监听取消；杀进程树 → drain → 保留部分 stdout/stderr；`_kill_process_tree` 返回 reaped bool，不可回收 typed `PYTHON_RUN_CANCEL_UNREAPED`；cancel 端点有界等待 + 跨进程 typed 披露。
- **WP3 Notebook 导入导出**：`notebook.py` 纯函数映射（code→单元格、markdown/raw→说明块、outputs 忽略提示、nbformat 4.5 导出）；2 MiB / 200 单元 typed 上限；往返代码序列一致。
- **WP4 变量与依赖**：`_sandbox_entry.py` opt-in `collect_state`（不调用用户代码、不返回对象本体）；`GET …/runs/{run_id}/state`；前端变量/依赖只读面板，缺失包标「运行环境不支持」。
- **WP5 整条流另存为工作流**：`to_workflow.py` 复用 from_session 参数模板化口径；AST 变量引用 → 依赖边 + input_roles 绑定元数据（运行期不展开为未知工具参数）；DAG 校验 + `save_workflow` 落库；前端 store 桥打开编辑器。
- **WP6 运行历史增强**：状态/时间过滤 + 只读重开（详情 + outputs 投影，不重跑）。
- **WP7 旅程**：j82（异步→轮询→取消→cancelled）、j83（导出→导入→整条流另存→编辑器步骤与依赖边）；`registry.ts` 末尾仅 +2 行。
- **WP8 测试**：后端新增 62 个用例（异步 14 / 中断 10 / Notebook 14 / 状态 6 / 整条流 10 / 守卫 6 + 真沙箱取消与状态安全 2）；前端新增 14 个 vitest 用例。
- **WP9 文档**：ADR-0348（Status: 已实现）、用户指南 zh/en、词表、CONTEXT.md。
- 新增：`app/services/python_exec/{executor,notebook,to_workflow}.py`、`frontend/components/python-workbench/state-panel.tsx`、`migrations/versions/0123_python_workbench_v2.py`、`docs/adr/0348-python-workbench-v2.md`、j82/j83、六个后端测试文件、planning 七件套。
- 修改：路由/schema/模型/runner/runs/entry、前端 workbench/cell/run-history/run-status/api client/i18n、迁移领号簿、官方派生快照（OpenAPI / field contract / api-docs / scope matrix / release readiness / frontend behavior / generated-artifacts / requirements.lock freshness）；`docs/integration/ownership.json` migration watermark 122→123。

## 接口变更清单

| 方法 | 路径 | 变更 |
|---|---|---|
| POST | `/api/v1/sessions/{session_id}/python/runs` | 新增 `mode=async` query；响应 union（同步终态 / 异步受理） |
| GET | `/api/v1/sessions/{session_id}/python/runs` | 新增 `status` / `since` / `until` 过滤 |
| GET | `/api/v1/sessions/{session_id}/python/runs/{run_id}/state` | **新增**：变量与第三方包摘要（无对象本体） |
| POST | `/api/v1/sessions/{session_id}/python/runs/{run_id}/cancel` | 语义升级为真中断（部分输出保留 + typed 边界） |
| POST | `/api/v1/sessions/{session_id}/python/notebook/import` | **新增**：.ipynb 导入 |
| POST | `/api/v1/sessions/{session_id}/python/notebook/export` | **新增**：.ipynb 导出 |
| POST | `/api/v1/sessions/{session_id}/python/workflow` | **新增**：整条流另存为工作流 |

全部 mutating 端点带 `require_owned_session`；`PUBLIC_MUTATING_ALLOWLIST` 零新增。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/python_exec/test_runs_async.py tests/unit/python_exec/test_runs_interrupt.py tests/unit/python_exec/test_notebook_roundtrip.py tests/unit/python_exec/test_run_state.py tests/unit/python_exec/test_to_workflow.py tests/unit/python_exec/test_runs_guard_limits.py tests/unit/python_exec/test_runs_sandbox_e2e.py::test_cancel_interrupts_real_process_and_keeps_partial_output tests/unit/python_exec/test_runs_sandbox_e2e.py::test_state_introspection_never_calls_user_len tests/test_api_auth_required.py -q --no-cov` → **104 passed**（62 新增 + 42 auth）。
- `pytest tests/unit/python_exec --no-cov -q` → **114 passed**（62 新增 + 52 既有）。
- `pytest tests/unit/test_python_exec_sandbox.py tests/unit/test_python_tools_contract.py tests/unit/test_python_exec_adversarial.py -q --no-cov` → **33 passed**（既有 Python 工具/沙箱零新增失败）。
- 真沙箱取消：`cancelled` + `stdout_summary` 含取消前 `tick-`；端到端耗时 **158.1ms**（`CANCEL_REAP_WAIT_S=6.0` 上限内；真实沙箱工作线程 setsid 后代也被回收）。
- Notebook 往返：导入→导出→再导入代码序列一致；超限 typed `NOTEBOOK_TOO_LARGE` / `NOTEBOOK_TOO_MANY_CELLS`。
- 整条流样例：cell1 `df = load()`、cell2 `out = df.head()` → step2 `dependencies=["step_1"]`、`input_roles={"df":"step_1.output"}`（运行期 input_bindings={}）。
- `alembic heads` → **0123_python_workbench_v2 (head)**；`alembic upgrade head`（临时 SQLite）→ **114 个迁移全过**；`alloc_migration.py --check` → **114 个通过**。本机无 PostGIS 服务端 / docker / sudo 权限，PostGIS 专属 drift 门禁由 CI Migration Gate 执行。
- `ruff check app/ tests/ main.py manage.py` → **All checks passed**。
- `pnpm run lint` → **退出码 0**；`pnpm run typecheck` → **退出码 0**。
- `pnpm run test:ci --maxWorkers=2` → **819 files passed / 7635 passed / 1 expected fail（退出码 0）**。
- `pnpm run build` → **退出码 0**（Next.js 生产构建 + 6/6 静态页生成）。
- Playwright j82/j83 → **2 passed (13.3s combined)**；measurements 分别 `asyncPosts=2/run1Polls=2/run2Polls=2/cancelHit=true` 与 `exportedCells=2/importedCells=1/workflowSteps=2`。
- `refresh_derived_artifacts.py --check` → **全部派生文件 fresh**；OpenAPI BREAKING=0（compatibility 测试 15 passed）。
- `check_integration_preflight.py --report` → **ok: true**（ownership / migration heads / ADR watermark / generated staleness 全过）。
- `rg -n ": any" frontend/components/python-workbench frontend/lib/api/python-exec.ts` → **0 命中**；`git diff --check` → **退出码 0**。
- `vitest run test/i18n/key-completeness.test.ts` → **12 passed**（zh/en 键集一致、静态引用与动态键棘轮全过）。
- 关键 Oracle 连续两遍：新增后端子集 62 用例两次通过；ruff 两次通过；frontend workbench vitest 39/39 两次通过。

## Review 意见与清偿（Independent Review）

- Reviewer：general-purpose 独立对抗 reviewer（只读）；初结论 FIX-FIRST，P0=0 / P1=10 / P2=7 / P3=1。
- P1 逐条清偿：inflight 清扫白名单、会话提交锁、queued/claim 取消竞态、注册/锁等待取消边界、reason_code 诚实披露、Linux /proc 逃逸后代补杀、lease 租约恢复、状态内省精确内置类型/metaclass 绕过、>64 步 typed 拒绝、input_roles 运行期元数据（均补回归测试，详见 `planning/.../REVIEW.md`）。
- P2/P3：Notebook 大单元格、轮询预算/瞬时重试、queued payload 释放帽、missing_packages 错误来源已修；保留 P2 为异步附属投影/脚本指纹/同步取消 UX/tab 重挂恢复（后续归属）。
- 最终复-review：**ACCEPT，P0=0 / P1=0**；无未处理 P0/P1。唯一非阻塞 P2 测试债已修强（EvilEq 可观察文件副作用）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：API additive（同步模式默认行为不变；新增 query / 端点 / 响应字段）；DB additive（0123 加列 + CHECK 扩词表）；OpenAPI BREAKING=0。
- 回滚方式：revert 本 PR 单 commit；异步模式无 flag（默认 sync，回滚后 ?mode=async 端点消失）；迁移 downgrade 将 queued 行收敛 cancelled 后删列。
- 残余风险：多进程/多实例部署下串行与取消为尽力而为（typed 披露，ADR-0348 记录）；动态 `globals()/eval` 数据依赖不可静态捕获；工作流 input_roles 表达绑定语义，既有 execute_python 运行时不做跨步骤变量注入；本机无 PostGIS，CI Gate 覆盖。
- 保留 P2（后续归属）：异步 staged_inputs/created_files/modified_files 投影、异步脚本指纹执行时复核、同步模式取消按钮 UX、tab 重挂恢复在途轮询。

## Out of Scope

- 不提供包安装接口；不做交互式内核常驻；不做协作编辑。
- 不改沙箱入口隔离语义、不改 `python_tools.py` 工具契约。
- 不新增前端依赖；不改 `frontend/package.json` / `pnpm-lock.yaml` / eslint / playwright 配置。
- 不合并 PR、不等线上 CI。

## CHANGELOG 条目草稿

- Python 执行工作台 v2：新增异步运行（会话 FIFO + 轮询）、真中断取消（部分输出保留 + typed 边界）、Notebook 导入导出、变量与依赖只读面板、整条流另存为工作流、运行历史过滤与只读重开（ADR-0348）。

## 截图

- `docs/assets/adr-0348-j82-async-cancel.png`
- `docs/assets/adr-0348-j83-notebook-workflow.png`

## 字段核对清单（自校验）

- [x] 标题含 type/goal-id 与 ADR 编号
- [x] 来源、baseline sha、Dedup 结论
- [x] 根因与证据含 file:line 级描述
- [x] 改动清单含新增/修改与关键契约
- [x] 验证命令可复制，含输出摘要与两遍一致结论
- [x] Review 意见与清偿（最终 ACCEPT，P0/P1=0）
- [x] 风险与回滚、Out of Scope
- [x] test:ci / build 最终结果回填
