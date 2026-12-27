# DEDUP MATRIX — GOAL-20261220-P4-PYTHON-WORKBENCH-V4

| 本波面 | 既有面（master `345d3c4aa`） | 判定 |
|---|---|---|
| 排队行续租任务（executor+runs） | `execute_queued_run` 等待环心跳（仅已出队行） | **互补不重复**：本波覆盖「未出队」段；等待环心跳保留原样（两段接力的口径在 D2 成文） |
| 环境锁 `env_lock.py` | `env_check.py`（声明解析 + importlib.metadata 可用性检查） | 复用其检查口径风格但不复用代码路径：锁是「运行产物 → 版本固化」，env_check 是「声明 → 当前环境核实」；verify 复用 importlib.metadata 同机制，不安装包的边界共用 |
| 对比端点 | `state_view`/`outputs_view`/detail 投影 | 只读消费既有投影列（state/outputs/input_refs），不新增第二套投影 |
| 回放端点 | detail 响应、`_script_fingerprint` 的工作区读取 | 复用 `resolve_workspace_path` 读脚本文件；不新增第二工作区读取路径 |
| 依赖图 preview | `to_workflow.build_steps_from_cells` | **直接复用同一 AST 函数**（D11），preview 是其只读投影 |
| 刷新恢复 draft-store | `workbench-cache.ts`（模块 Map，tab 切换）+ sessionStorage（在途轮询） | 三层各管一段：模块缓存=tab 切换、sessionStorage=在途轮询、localStorage=未保存草稿（D10）；互不替代 |
| j95 | j82（取消）/j83（notebook→workflow）/j91（env→publish） | 场景不相交（对比/回放/刷新恢复）；stub 形状抄 j91 |
| 两进程测试 | `test_run_lock.py` 单进程模拟跨实例 | 本波补真实两进程域（仓库先例 `test_gc_process_recovery_review.py`），不重复单进程模拟 |

## 并行波次占用面核查（越界即不合格）
- P1：工作流文件、守卫脚本、`docs/quality/README.md` CI 节 —— 本波不触碰
- P2：派生文件、生成脚本、`requirements.lock`、`CHANGELOG.md`、`.goal-loop-ledger.md`、`tests/unit/test_session_fork_merge.py` —— 本波不触碰（`refresh_derived_artifacts.py --check` 只跑检查，漂移若属 P2 在 PR body 记录归属）
- P3：`app/core/ssrf_http.py`、strict 清单、j94、新增工具契约 —— 本波不触碰
- P5：`app/services/workflow_runtime/notification*`、通知路由面板、j93 —— 本波不触碰
- `app/services/jobs/store.py` 只读借鉴 —— 不改
- `app/services/python_exec/_sandbox_entry.py`、`app/tools/python_tools.py` —— 不改
