# BASELINE — P3 信任边界收口（2026-12-19）

- 实际基线：origin/master `fe917e044`（Merge #2471）。目标文本原写 `99d13429`（2026-12-18），启动时以实际头部为准（协议第 3 条）。
- 关键状态变化：**#2469 与 #2470 在启动前已被合并**（`e0d31b899` 合入 #2469；#2470 经 #2471 hotfix `1feba2522` cherry-pick 到 master）。按目标预案切换为「复跑 + 补测」模式：
  - WP1 = 新头部复跑 #2469 七组测试 + 九条约束核对；
  - WP2 = 复跑 worldbank 测试 + 补六类地址类测试。
- worktree：`../wt-20261219-p3`（分支 `zcode/p3-trust-boundary-closeout-20261219-fe917e044`）。
- Python：系统 3.12.15 无 pytest；复用主仓 venv `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（pytest 9.2.0，worktree 内 `import app` 解析正确）。
- 开放 PR：仅 #2473（P4 e2e）、#2472（P1 流水线）——无文件冲突；开放 issue 0。

## WP1 复跑证据（第 1 轮）

```
pytest tests/unit/test_python_exec_adversarial.py tests/unit/test_trust_boundary_authz.py \
  tests/unit/test_job_stale_heartbeat_fence.py tests/unit/test_project_exchange_session_owner.py \
  tests/unit/test_session_data_redis_p2_review_fixes.py \
  tests/unit/workflow_runtime/test_v6_durable_journal_recovery.py \
  tests/unit/extensions_platform/test_worker_projection_v3.py tests/unit/test_worldbank_tools.py
→ 76 passed, 2 warnings in 163.10s
```

九条约束在新头部逐一核对成立（rlimit/Win32 内存帽、工作区外 open 拒绝、socket.connect 拦截、
exchange session 归属、durable job 归属判定、匿名发布不共用 anonymous、/static 平台管理员口径、
清扫心跳复查、MapSpec 并发回 false、租约丢失取消、tool_candidates 宿主工具点名拒绝）——由
test_python_exec_adversarial / test_trust_boundary_authz / test_job_stale_heartbeat_fence /
test_project_exchange_session_owner / test_v6_durable_journal_recovery / test_worker_projection_v3
在新头部全绿背书。

## 并行波次占用面核对

P1：工作流文件/分诊脚本/派生文件/CHANGELOG —— 本目标 diff 不含。
P2：六个后端分片残余测试 —— 本目标 diff 仅适配 `tests/unit/test_local_stats_data.py::test_poi_online_fallback_preserves_string_bbox`（UA 契约适配，12-15 红榜未认领该用例，见 LEDGER 第 6 轮）。
P4：frontend/e2e、quality-e2e.yml —— 不含。
P5：data_fabric 路由/适配器/元数据/查询契约 —— 本目标只动 `app/services/data_fabric/security.py`（re-export 收敛到 kernel）。
P6：vendor pin、scripts/pi_*、model_runtime/** —— 不含。
