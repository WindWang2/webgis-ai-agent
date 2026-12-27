# PLAN — GOAL-20261220-P4-PYTHON-WORKBENCH-V4（八个工作包）

基线 origin/master `345d3c4aa`；worktree `../wt-20261220-p4`；新 ADR **0358**；迁移号新领（0127，经 alloc 脚本）。

## WP1 排队行续租（R3-2 修复）
- `executor.py`：`_LEASE_RENEWERS`/`_LEASE_RENEW_TASKS` 记账（与 dispatcher 同构）；`lease_renewer_task()` 只读视图；`_ensure_lease_renewer()`（幂等单例）；`_run_lease_renewer()`（延迟导入 runs 解环；CancelledError re-raise）；`enqueue()` 里与 `_ensure_dispatcher` 并排拉起。
- `runs.py`：`renew_queued_rows_lease_loop(session_id)` —— 每轮读 `executor.queue_of(sid)`，空即返回；条件 UPDATE（仅 `status='queued'`）续 `now+ORPHAN_SWEEP_GRACE_S`；周期读模块全局 `QUEUE_HEARTBEAT_INTERVAL_S`（测试可注入）；RuntimeError（无 DB 工厂）静默退出；其他异常告警下一轮重试。
- 测试：单进程 14 条（`test_runs_queued_lease_renewer.py`：租约推进×3、会话隔离、不复活终态行、他实例清扫豁免、真实失联收敛、退出×2、限时取消、单例、重启、无工厂退出、瞬时 DB 抖动恢复）+ 两进程 1 条（`test_queued_lease_two_process.py`，spawn + 共享 SQLite：子进程持有队列续租，主进程反复清扫 0 误扫；SIGKILL 后宽限期收敛 EXECUTOR_LOST）。

## WP2 环境锁文件
- 数据源（审计确认）：`_sandbox_entry._collect_run_state` 已按 sys.modules 前后差集记录「本次实际 import 的第三方 top-level 模块 + importlib.metadata 版本」→ `row.state["packages"]` + `row.state["introspected"]`。沙箱零改动。
- 新模块 `app/services/python_exec/env_lock.py`：`build_env_lock_from_state(state) -> Optional[dict]`（`{generated_at, packages:[{name,version}]}`；introspected 缺席 → None）；`verify_env_lock_against_runtime(lock) -> (ok, diffs)`（`importlib.metadata.version` 对照，missing/version_mismatch 逐项列出；不安装任何包）。
- 模型/迁移：`python_exec_runs` 加 3 个 nullable JSON 列：`env_lock`、`env_requirements`（声明原文，回放数据面）、`replay_of_run_id`（WP4 来源标注；String 列）。迁移号新领，down_revision=0126。
- 端点：`POST /runs/{run_id}/env-lock`（从行 state 生成并落 `env_lock`，返回锁视图；非内省运行 typed 422 `PYTHON_ENV_LOCK_UNAVAILABLE`）；`POST /runs` 请求体加可选 `verify_env_lock_run_id`（同会话运行；不一致 → `_reject_run_for_env` 同款 failed 行 + `PYTHON_ENV_LOCK_MISMATCH` 逐项差异，不进沙箱）。
- detail 响应加 `env_lock` / `env_requirements` / `replay_of_run_id` 投影。
- 测试 ≥8：生成（内省可用/缺席）、查看、按锁校验一致放行、版本不一致逐项拒绝、包缺失拒绝、跨会话引用拒绝、异步路径同样校验、零安装副作用。

## WP3 运行对比
- 端点：`GET /runs/{run_id}/compare/{other_run_id}`（两个 `get_run_row` 会话归属守卫，404 不泄漏存在性）。
- 服务函数 `compare_runs(source, target) -> dict`：脚本指纹（sha/bytes/label/same）、input_refs 增删、产物清单增删、变量摘要（名/类型增删改）、导入包（名/版本增删改）、耗时（两侧 ms + delta）、状态。
- schema：`PythonRunCompareResponse`（嵌套 diff 结构）。
- 前端：`RunCompareView` 组件（历史面板选择两次运行 → 并排视图）；i18n 新键。
- 测试 ≥8：各维度 diff、同会话守卫、跨会话 404、畸形 state 容错、终态行语义。

## WP4 回放
- 端点：`POST /runs/{run_id}/replay` → `PythonRunReplayDraftResponse`（**不建行、不执行**）：script_path 运行读工作区文件带入原文；inline 运行 `code=null + code_available=false + reason`（代码不落库隐私口径不变，诚实缺席）；input_refs 与 env_requirements（新列）带入。
- 标注：`POST /runs` 加可选 `replay_of`（同会话存在性校验，落 `replay_of_run_id`）。
- 前端：历史面板「回放为草稿」→ 载入单元格草稿（不自动运行）+ 记录来源运行，提交时携带 `replay_of`。
- 测试 ≥6：script_path 回放全文、inline 诚实缺席、input_refs/env 声明带入、不执行断言（无新行）、replay_of 校验（不存在拒绝、成功落列）、会话归属守卫。

## WP5 单元格依赖图
- 后端：`to_workflow.py` 增 `preview_flow_graph(cells) -> {nodes, edges}`（复用 `_assigned_names`/`_loaded_names` AST 口径；动态 globals/eval 不捕获的既有口径不扩大）；端点 `POST /python/workflow/preview`（只读语义；`require_owned_session` 归属守卫照挂）。
- 前端：`CellDependencyGraph.tsx` 原生 SVG；节点=步骤（与另存工作流步骤同编号）、边=依赖；键盘可达（节点 tabIndex=0 + 方向键导航 + aria-label）。
- 测试：后端 preview 纯函数 ≥4；前端 vitest ≥3（渲染/节点数/键盘导航）。

## WP6 整页刷新恢复
- 新模块 `frontend/components/python-workbench/draft-store.ts`：localStorage `geoagent-python-workbench-drafts`，按 sessionId 键控；容量帽（≤30 单元格 / 256KB，超帽丢弃最旧）；`saveDrafts/loadDrafts/clearDrafts`。
- `workbench.tsx`：模块缓存未命中（整页刷新）时从 localStorage 恢复 + 横幅「已恢复未保存的草稿」+ 横幅内清除按钮；设置区常驻「清除本地草稿」（存在草稿时可见）。
- 服务器历史仍是权威视图（恢复的是未保存草稿，不冒充历史）。
- 测试：vitest ≥4（保存/恢复/容量帽/清除 + 刷新恢复横幅）。

## WP7 旅程 j95
- `frontend/e2e/journeys/j95-python-compare-replay-restore.journey.ts`（mock 档 stub：两次运行 → 对比视图断言脚本指纹与产物差异 → 回放为草稿 → reload → 草稿恢复横幅）；`registry.ts` 末尾追加 1 行。
- 既有 j82、j83、j91 原样通过。

## WP8 测试与文档
- 后端新增 ≥40：续租 15（14+1 两进程）、环境锁 ≥8、对比 ≥8、回放 ≥6、守卫与上限 ≥6（并入各文件）。
- 前端 vitest ≥14；对抗用例 `test_python_exec_adversarial.py` 原样通过。
- ADR-0358、`docs/user-guide/python-workbench{,.en}.md`、`UBIQUITOUS_LANGUAGE.md`、`CONTEXT.md`。

## 收尾门禁（顺序）
ruff → alembic upgrade head/heads（SQLite）→ alloc --check → auth → adversarial → refresh_derived_artifacts --check → 新增子集两遍 → 前端 typecheck/lint/test:ci/build → j95+j82+j83+j91 → `rg ": any"` → diff 越界核查 → 独立 review → PR。
