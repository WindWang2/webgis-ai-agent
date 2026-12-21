# ADR-0358：Python 执行工作台 v4（排队行续租 + 环境锁文件 + 运行对比与回放 + 单元格依赖图 + 整页刷新恢复）

**Date:** 2026-12-21（基线 2026-12-20）
**Status:** 已实现
**Branch:** `zcode/p4-python-workbench-v4-20261220-345d3c4a`
**Baselines:** origin/master `345d3c4aa` · ADR-0354（工作台 v3）· R3-2 残余（v3 PR_BODY / DECISIONS D13 原文）· 沙箱入口 `_sandbox_entry.py` 隔离语义零改动

## Context

v3 明确后置的 R3-2 与三块可复现性缺口：

1. **R3-2**：本进程 FIFO 队列里**尚未出队**的行只有建行时 15s 宽限租约
   （`ORPHAN_SWEEP_GRACE_S`）；清扫白名单是进程内的，多实例下该会话的
   任意读写被路由到另一实例时，对方 `sweep_stale_runs` 会把它们扫成
   `PYTHON_RUN_EXECUTOR_LOST`（单实例不受影响）。完整修复需要一类按
   会话常驻的后台心跳任务，与 v3 实测过的「清理路径吞取消 → 进程挂起」
   同类风险，因此 v3 后置；
2. 环境声明单元格只做可用性检查，运行结束后没有可复现的环境固化；
3. 两次运行之间没有结构化对比；历史运行无法回放为草稿；
4. 单元格流只在 tab 切换时保留（模块缓存），整页刷新即失。

## Decision

### WP1 排队行租约续租（R3-2 修复）

`executor.py` 新增 `_LEASE_RENEWERS`/`_LEASE_RENEW_TASKS`（与 dispatcher
同构记账：名字化 task + 字典 + 强引用集合防 GC）+ `_ensure_lease_renewer`
（幂等单例，`enqueue` 里与 `_ensure_dispatcher` 并排拉起）+ 只读视图
`lease_renewer_task()`。DB 面在 `runs.py`：`renew_queued_rows_lease_loop`
每 `QUEUE_HEARTBEAT_INTERVAL_S`（宽限期 1/3 = 5s）给仍在
`executor.queue_of` 里的行做条件 UPDATE（仅 `status='queued'`）续
`now+ORPHAN_SWEEP_GRACE_S` —— 行被认领后由 `execute_queued_run` 等待环
心跳接手（既有口径不变），被取消后从队列消失。生命周期：队列空即 return，
`enqueue` 再启；**取消语义与 dispatcher 同款**：`CancelledError` 直接
re-raise（绝不吞）；DB 工厂缺席（RuntimeError）静默退出（单实例退化，
与 `_watch_run_lock` 同款）；进程退出 → task 随事件循环消亡 → 行由其他
实例按既有宽限期收敛（期望行为，两进程用例钉住）。

验证矩阵：单进程 14 用例（租约推进 ×3 / 会话隔离 / 不复活终态行 /
他实例清扫豁免 / 真实失联收敛 / 退出 ×2 / 限时取消 / 单例 / 重启 /
无工厂退出 / 瞬时 DB 抖动恢复）+ **真实两进程** 1 条（spawn + 共享
SQLite，子进程持有队列续租，主进程以自己空白账面反复 sweep → 0 误扫；
SIGKILL 后宽限期收敛 typed `EXECUTOR_LOST`）。

### WP2 环境锁文件

数据源 = 沙箱既有内省：`_collect_run_state` 按 `sys.modules` exec 前后
差集记录「本次实际 import 的第三方 top-level 模块 +
`importlib.metadata` 版本」，随终态收口落 `state.packages`（`introspected`
标记区分内省可用与缺席）。新模块 `env_lock.py`：

- `build_env_lock_from_state(state)` → `{generated_at, packages:[{name,
  version}]}`（同名去重、排序、帽 100；内省缺席 → None，调用方 typed
  422 `PYTHON_ENV_LOCK_UNAVAILABLE`，不伪造锁；生成时无法固化版本的
  命名空间包记 `version=None`）；
- `verify_env_lock_against_runtime(lock)` → 逐项对照当前解释器
  （只读 `importlib.metadata`，与 `env_check` 同机制同一解释器前缀等价
  性口径）：缺失 → `missing`；版本不符 → `version_mismatch`
  （locked/installed 对）；`version=None` 的条目只查存在性不比版本 ——
  包缺失仍如实报 missing（环境确实变了），不因无版本而放行。
  **仍然不安装任何包。**

模型加列（迁移 **0127**，幂等守卫 DDL，downgrade 对称）：`env_lock`
（JSON）、`env_requirements`（声明原文，WP4 回放数据面）、
`replay_of_run_id`（WP4 来源标注）。端点：`POST /runs/{run_id}/env-lock`
（生成并落 `env_lock`，detail 响应携带 → 界面可查看 / 复制）；`POST
/runs` 请求体加 `verify_env_lock_run_id`（**引用同会话持锁运行**，服务端
读锁而非客户端内联传锁 —— 锁的权威在服务端）：一致放行；不一致 → 与
环境声明拒绝同款 failed 行 + `PYTHON_ENV_LOCK_MISMATCH` + 逐项差异落
`result_data.env_lock_verify`，不进沙箱、不排队。同步与异步路径同口径。
时点语义（如实披露）：按锁校验在**提交时点**执行 —— 异步运行排队数分钟后
执行环境可能漂移且不在认领时复检（认领时点复检属后续波次）。

### WP3 运行对比

`run_compare.py` 纯只读投影（数据面全部来自既有列：`code_sha256` /
`input_refs` / `outputs` / `state` / `duration_ms`）：脚本指纹（相等且
非空才算 same —— 双侧缺席不冒充相同）、输入引用增删、产物清单增删、
变量摘要（名/类型增删改）、导入包（名/版本增删改）、耗时（两侧 ms +
delta）。端点 `GET /runs/{a}/compare/{b}`：两次 `get_run_row` 会话域
守卫（跨会话不可见 → 404 不泄漏存在性）。前端 `RunCompareView` 并排
视图：历史面板两次点选「对比」→ 并排渲染差异（added=仅后者 / removed=
仅前者），带清除入口。

### WP4 回放为草稿（只读；不自动执行）

端点 `POST /runs/{run_id}/replay` → 草稿投影（**不建行、不执行**）：
script_path 运行读工作区文件带入原文（工作区是代码原文的权威）；
**inline 运行代码从未落库（隐私口径不变）→ `code_available=false` +
`code_source="inline_unretained"` 诚实缺席**。`input_refs` 与
`env_requirements`（新列）随草稿带入。前端：历史面板「回放」→ 载入
代码格 + env 声明格 + 回放横幅；代码来源三级：服务端有（script_path）
→ **本机草稿记忆**（工作台 inline 运行在提交成功时于本机记住
run_id → 代码，横幅披露「取自本机」—— 服务端不落库的口径下，工作台
自有运行的原文只能来自本机；跨浏览器不迁移）→ 诚实空码格。
提交面：`POST /runs` 加 `replay_of`（服务端校验同会话存在性，typed 404
面），落 `replay_of_run_id` —— 回放横幅激活期间提交的运行回指来源；
回放本身零副作用。

### WP5 单元格依赖图

`to_workflow.py` 加 `preview_flow_graph(cells)`：与「另存为工作流」共用
`build_steps_from_cells`（AST `_assigned_names`/`_loaded_names` 推导
权威）—— preview 是其**只读**投影（不校验 DAG、不落库、不建工作流）；
动态 globals / eval 无法静态捕获的既有口径不扩大。端点
`POST /python/workflow/preview`（`require_owned_session` 照挂）。前端
`DependencyGraphView`：原生 SVG（节点 = 将生成的步骤，边 = 变量依赖，
就近绑定标注）；键盘可达（节点 `tabIndex=0` + `role="button"` +
aria-label，↑↓/Home/End 在节点间移动焦点）。

### WP6 整页刷新恢复

新模块 `draft-store.ts`：未保存单元格草稿入 localStorage（键
`geoagent-python-workbench-drafts:{sessionId}`，**严格按会话区分**；
容量帽 30 单元格 / 256KB，超帽丢最旧，单条超帽诚实放弃不截断；全空流
不落盘；可清除）。恢复决策唯一入口 `loadRestorableDrafts`：会话选中 →
读该会话；会话未选中（mock 档刷新后面板会话不重建）→ **恰只有一个**
会话有草稿才恢复（横幅披露来源会话），多会话时不猜。三层缓存职责互不
替代：模块缓存 = tab 切换、sessionStorage = 在途轮询（v3）、localStorage =
未保存草稿（本波）。恢复横幅显式披露「本地存储；服务器历史仍是权威视图」；
恢复守卫不覆盖用户已输入内容（pristine 判定）；恢复判定未完成前持久化
不落盘（防会话到位首轮渲染误删草稿）。运行代码本机记忆
（`geoagent-python-workbench-run-codes:{sessionId}`，帽 50 条 FIFO）
服务 WP4 回放。

### WP7 旅程 j95

`j95-python-compare-replay-restore.journey.ts`（mock 档 smoke）：两次
同步运行 → 对比视图断言脚本指纹不同与产物增删 → 回放为草稿（stub 镜像
真后端 inline 诚实缺席；UI 经本机记忆带回原文，`syncPosts` 保持 2 证明
不自动执行）→ 刷新页面 → 恢复横幅（披露来源会话）+ 编辑器内容仍在。
`registry.ts` 末尾追加 1 行。既有 j82 / j83 / j91 原样通过。

## 端点与契约变更清单

| 变更 | 面 |
|---|---|
| `POST /sessions/{sid}/python/runs/{run_id}/env-lock` | 新端点（生成环境锁；422 typed 内省缺席） |
| `GET /sessions/{sid}/python/runs/{a}/compare/{b}` | 新端点（运行对比；只读） |
| `POST /sessions/{sid}/python/runs/{run_id}/replay` | 新端点（回放草稿；只读，不建行不执行） |
| `POST /sessions/{sid}/python/workflow/preview` | 新端点（依赖图预览；只读） |
| `POST /sessions/{sid}/python/runs` 请求体 | +`verify_env_lock_run_id`、+`replay_of`（均可选；extra=forbid 保持） |
| `GET …/runs/{run_id}` detail 响应 | +`env_lock`、+`env_requirements`、+`replay_of_run_id` |
| typed 词表 | +`PYTHON_ENV_LOCK_UNAVAILABLE`（422）、`PYTHON_ENV_LOCK_MISMATCH`（failed 行）、`PYTHON_ENV_LOCK_SOURCE_NOT_FOUND` / `PYTHON_REPLAY_SOURCE_NOT_FOUND`（404） |

## 迁移

0127（领号 `zcode/p4-python-workbench-v4-20261220-345d3c4a`，段位登记
`.alloc.json`；`down_revision=0126_python_workbench_v3`）：`python_exec_runs`
加 3 个 nullable 列（`env_lock` / `env_requirements` JSON、
`replay_of_run_id` String(36)）；幂等守卫 DDL（0126 同款）；downgrade
反序 drop；无 Boolean 列（无整数字面量问题）；`alembic upgrade head`
SQLite 全链通过，`alembic heads` 恰 1。

## 测试

- 后端 +44：续租 15（单进程 14 + 真实两进程 1）、环境锁 10、对比 8、
  回放 7、依赖图 preview 3、迁移护栏 +1（0127 列集合聚合 + 领号断言）；
  沙箱对抗用例 `test_python_exec_adversarial.py` 原样通过；
- 前端 vitest +18（draft-store 6 / 刷新恢复 2 / 对比 4 / 环境锁 1 /
  回放 2 / 依赖图 3 —— 含键盘导航）；
- Playwright：j95 新增通过；j82 / j83 / j91 原样通过。

## 边界（明确不做）

- 不提供包安装接口（锁校验只读）；不延长孤儿清扫宽限期掩盖问题（只加
  排队期续租）；不做交互式内核常驻、协作编辑；不改 `_sandbox_entry.py`
  隔离约束与 `python_tools.py` 工具契约；不改 `app/services/jobs/store.py`；
  代码不落库的隐私口径不变（回放对 inline 运行的原文来自工作区文件或
  本机记忆，服务端仍不存原文）；不合并 PR、不等线上 CI。
- 本机限制（如实）：无 docker / PostgreSQL server，迁移验证 = SQLite
  全链 + `alloc_migration.py --check` + 迁移护栏测试；真实 PostGIS 由
  CI db-migrations lane 覆盖。
