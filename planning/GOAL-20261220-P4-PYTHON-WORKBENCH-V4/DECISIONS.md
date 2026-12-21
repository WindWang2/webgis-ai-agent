# DECISIONS — GOAL-20261220-P4-PYTHON-WORKBENCH-V4

## D1 续租任务放 executor 还是 runs？
候选：① 全放 `executor.py`（队列生命周期在那）；② DB 写放 `runs.py`、生命周期记账放 `executor.py`。选 ②：`runs.py` 已有 `_session_factory`、租约常数与 `execute_queued_run` 等待环心跳的先例（DB 面同处一文件）；executor 与 runs 有既有导入环，`_run_lease_renewer` 用与 `_drain_session` 相同的延迟导入解环。取消语义与 dispatcher 同款：`CancelledError` re-raise（v3 review 实测「清理路径吞取消 → 进程挂起」的同类风险，绝不吞）。

## D2 续租范围：只续「仍在队列里」的行
条件 UPDATE 带 `status=='queued'` 守卫：行被认领（→running）后由 `execute_queued_run` 的等待环心跳接手（既有 5s/15s 口径不变）；行被取消/清扫后从队列消失。续租不触碰终态行，也不复活被他实例收口的行（D9 用例钉住）。租约值与等待环心跳同口径 `now+ORPHAN_SWEEP_GRACE_S`。

## D3 生命周期：队列空即退出、enqueue 再启、进程退出即停
每会话单例 task（`_ensure_lease_renewer` 幂等，与 `_ensure_dispatcher` 同记账结构：名字化 + 字典 + 强引用集合防 GC）。队列空 → 循环 return；再次 enqueue → ensure 拉起新 task。进程退出 → task 随事件循环消亡 → 续租停止 → 行由其他实例按既有 15s 宽限期收敛（期望行为，两进程用例阶段二钉住）。

## D4 环境锁的数据源 = 沙箱既有内省，沙箱零改动
`_sandbox_entry._collect_run_state` 已按 `sys.modules` exec 前后差集记录「本次实际 import 的第三方 top-level 模块 + `importlib.metadata` 版本」（帽 100），随 `_finalize_with_outcome` 落 `row.state.packages`，`introspected` 标记区分「内省可用」与「缺席」。锁生成直接读该列 —— 不在沙箱里加 import 钩子、不改 `_sandbox_entry.py`（隔离约束不动的边界）。内省缺席（cancelled/timeout/未收集）→ typed 422 `PYTHON_ENV_LOCK_UNAVAILABLE`，不伪造锁。

## D5 按锁校验引用运行而非内联传锁
`POST /runs` 加 `verify_env_lock_run_id`（服务端读同会话运行行上的锁）而非让前端内联传锁 JSON —— 客户端可传任意内容，引用运行保持锁的权威在服务端。校验器用 `importlib.metadata.version` 在服务进程对照（与 env_check 同解释器前缀口径，v3 已披露的等价性边界不变）；**仍然不安装任何包**。不一致 → 与环境声明拒绝同款 failed 行 + `PYTHON_ENV_LOCK_MISMATCH` + 逐项差异（missing / version_mismatch + locked/installed 版本对）。

## D6 回放对 inline 运行诚实缺席
模型口径「代码不落库」（`python_exec_run.py` docstring：原文留在工作区脚本文件/调用方）。回放端点对 script_path 运行读工作区文件带入全文；对 inline 运行返回 `code_available=false` + typed 缺席原因 —— 不为回放引入代码落库。旅程与 UI 用 script_path（save_as）路径演示完整回放。

## D7 回放不建行、不执行
`POST /runs/{run_id}/replay` 只读返回草稿（script/input_refs/env_requirements 投影），由用户在前端确认后经既有 `POST /runs` 提交。来源标注走提交参数 `replay_of`（同会话存在性校验，落新列 `replay_of_run_id`）—— 草稿本身不落库，运行记录才标注来源。

## D8 对比端点形状：GET + 路径双 id + 双 get_run_row 守卫
`GET /sessions/{sid}/python/runs/{a}/compare/{b}`。守卫照 `get_run_row` 既有会话域语义（跨会话访问不可见 → 404 不泄漏存在性）。变量/包摘要只在名称与类型层面比较（state 投影本就不含对象本体）；耗时比较含两侧 duration_ms 与 delta。

## D9 续租的测试矩阵：单进程域 + 真实两进程域
仓库内 `tests/unit/python_exec` 无真实两进程先例（跨实例全是单进程模拟）。本波补：单进程 14 条（生命周期/租约面/守卫）+ `spawn` 上下文真实两进程 1 条（照 `test_gc_process_recovery_review.py` 的共享 SQLite 文件先例）：子进程持有队列续租、主进程以**自己空白的执行器账面**反复 sweep（无 monkeypatch，即真实跨实例）→ 0 误扫；SIGKILL → 宽限期后收敛。时间常数子进程内自设（2s/0.5s），总时长 ~8s。

## D10 刷新恢复用 localStorage 且与在途轮询的 sessionStorage 并存
v3 已用 sessionStorage 恢复在途运行轮询（`workbench-cache.ts`）。本波未保存**草稿**（单元格文本）用 localStorage（跨整页持久、按会话键控、容量帽 30 条/256KB、可清除）；两者职责不同不合并。恢复横幅显式披露「未保存的草稿」，服务器历史仍是权威视图 —— 不把 localStorage 草稿冒充历史。

## D11 依赖图复用 to_workflow 的 AST 口径
`to_workflow.py` 的 `_assigned_names`/`_loaded_names` 已是「另存为工作流」的依赖推导权威；preview 端点直接复用（同一函数产步骤与边），前端 SVG 只做呈现。动态 globals/eval 无法静态捕获的既有口径**不扩大**（与 v3 披露一致）。

## D12 迁移单列一档：三个新列一次领号
`env_lock` / `env_requirements`（JSON nullable）+ `replay_of_run_id`（String nullable）一个迁移（0127），照 0126 模板：幂等守卫（列存在才跳过）、downgrade 对称 drop、无 Boolean 列（无整数字面量问题）。
