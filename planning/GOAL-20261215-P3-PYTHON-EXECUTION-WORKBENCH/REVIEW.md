# REVIEW — GOAL-20261215-P3 Python 执行工作台（独立对抗 review）

- Reviewer：独立只读 subagent（与实现者不同上下文，攻击者视角 10 攻击面）
- 结论：**ACCEPT-AFTER-FIXES** → P1×2 / P2×3 全部当轮清偿（见下），P3-1/2/3/4/7 同批清偿，P3-5/6 如实披露
- 计数：P0 ×0 / P1 ×2（已清偿）/ P2 ×3（已清偿）/ P3 ×7（5 清偿 + 2 披露）

## 逐条清偿

- **P1-1 图层挂载缺 `_refId` → 图层永不取数** → workbench.tsx addToLayer 补 `_refId: refId` + 挂载后经统一数据面调度器 `requestRefFC` → `updateLayer(source=fc)` 回填（照 use-sse-stream.ts:817-860 挂载链），失败进 `markRefSourceFailed` 墓碑；vitest 断言 `_refId`（P3-4）。复验：vitest 25 passed + j79 通过。
- **P1-2 cancel 收口被 create_run 终态无条件覆写** → 终态/crash/CancelledError 收口与 cancel_run 全部改为原子条件更新 `UPDATE … WHERE status='running'`；cancel 先落地则终态不写（rowcount=0），响应 status/ok 以 DB 行为准。回归测试 `test_cancel_wins_over_concurrent_finalize`。
- **P2-1 客户端断连（CancelledError）留 running 尸体** → `except asyncio.CancelledError` 先收口 `PYTHON_RUN_CANCELLED_CLIENT` 再上抛。测试 `test_finalize_writes_terminal_when_no_cancel` / crash 路径已有。
- **P2-2 同会话并发 POST 刷库** → create_run 入口查在途 running 行 → `RunBusyError` → 路由 typed 409。测试 `test_busy_409_when_running_row_exists`。
- **P2-3 会话切换不重挂、缓存键污染** → context-panel 两处挂载加 `key={sessionId ?? 'none'}`（会话切换强制重挂读回该会话缓存）。
- **P3-1 GET /workspace 写副作用**（ensure_workspace 建目录）→ 改 `get_workspace_root` + 缺席空树/typed 404，subdir 越界校验先于缺席短路。
- **P3-2 script_path 运行指纹为空串误导** → 尽力哈希工作区脚本文件内容（缺失留空，不伪造）。
- **P3-3 历史顺序未断言** → 用 distinct created_at 断言新→旧排序契约。
- **P3-7 私有常量跨模块引用** → `RUN_HISTORY_CAP` / `WORKSPACE_LIST_CAP` 去下划线公开。
- **P3-5（披露）** schema max_length 计字符、runner 计字节：非 ASCII code 超 256KiB 字节时由 runner 层 VALIDATION_ERROR 收口（响应 200 + failed），不在 schema 422 拦截 —— 双层守卫语义如实记录于 ADR。
- **P3-6（披露）** outputs 冻结快照中的 download_url 带 1h 签名，到期后历史/outputs 面下发死链（重新运行即可再签）—— 残余风险记入 PR。

## 待审面

1. 后端：app/api/routes/python_exec.py（6 端点鉴权/scope/404 语义）、runs.py（状态机收口/崩溃兜底）、schema（extra=forbid/上限）、迁移 0121 与模型一致性、env.py/models/__init__ 登记。
2. 前端：python-exec.ts（transport 纪律）、workbench/cell/outputs/run-status/run-history（键盘可达/i18n/`: any`=0）、context-panel 挂载（desktop+mobile 各 1 块）、hud-types/nav-rail/workbenchSlice append-only。
3. 测试：48 后端 + 25 前端 + j78/j79。
4. 文档：ADR-0345、用户指南 zh/en、词表、CONTEXT.md。

## 已知环境项（非代码缺陷）

- `refresh_derived_artifacts.py --check` 的 lockfile-freshness 项在 HEAD 基线即漂移（uv 0.13.1 pinned 重编译 vs 已提交 lock 不一致；`--no-cache` 复现，PyPI 时间耦合闸——工具 docstring 自述「上游 PyPI 发版即红」，根因登记 planning/GOAL-20261210-P1-*/DECISIONS.md D5）。本分支不改 requirements.lock（目标红线），该项按基线既有失败如实披露。
