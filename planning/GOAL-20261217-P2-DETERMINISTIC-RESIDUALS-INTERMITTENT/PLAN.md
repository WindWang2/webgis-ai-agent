# PLAN — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

基线 `origin/master @ b828b3f90`；八个工作包；构建节流（中间只跑单文件定向命令、分片全量收尾各 1 遍、前端只跑 Playwright 定向冒烟不构建、`-n 2`、并行度 ≤2）。

## WP1 基线复核 → BASELINE.md
红灯清单（12-16 版）7 项逐项在 b828b3f90 上单文件定向复跑；对账表入 BASELINE §一。
**状态：完成。** 结论：structural_perf 已被 #2456 跨波清偿（实测==基线逐字节）；debt_ratchet 仍红（新违规由 #2457–#2461 带入，本波 WP3 清偿）；间歇 3 例单跑全绿；golden_surface / 会签复验通过；分片 3/4 归 WP6。

## WP2 结构性能门
逐键实测（复刻 fixture 口径脚本）→ 全键实测==基线（#2456 bless 后 #2457–#2461 零净增）→ 闸绿、本波零键改动；变化键来源=#2456 分支 `3ede9dc0b`/`696a8eb21`（贴前后值表入 BASELINE §二）。
**状态：完成。** 无压缩/无基线改动（无可压缩差值——差值已为零）。

## WP3 Debt Ratchet 四类违规收敛 + 基线下调
check 报违规：unannotated_defs（pi_surface_budget_report.py L214 ×1、scripts/pi_tool_description_budget.py L43/L63 ×2、总量 1871>1870）+ dict_str_any（9561>9530）。
1. 归属：git diff 314a441fa..b828b3f90 逐文件对账 → +34 全部在 #2457/#2458/#2459 系 9 文件（DECISIONS D2 表）。
2. 修复：34 处 `*[str, Any]` → `*[str, object]` 具名化（最终落在 7 个 app 文件；另脚本 2 函数 + `_spy` 返回注解）。
3. 自引入 F401 ×5 清偿（`Any` 未用导入）。
4. 基线下调（只减不增，手术 2 行）：dict_str_any 9530→9526、unannotated_defs_pct 7.2→7.06。
5. 行为回归：cartography_ramp_editor 55、countersign+workflow_templates 37、pi_budget 面 18 —— 全绿。
**状态：完成。** 残留披露：`ruff check app/ tests/ main.py manage.py` 在 b828b3f90 上本有 1 个 DTZ001（tests/unit/python_exec/test_runs_orchestration.py:314，P3 占用文件，127cfde21/#2457 带入）——不越界修，红灯清单归属 P3。

## WP4 负载型间歇
1. 取消收敛竞态：`_await_task_set_convergence`（10s 有界窗，断言原文保留）→ 单跑×2 + `-n 2`×2 全绿。
2. ws_collab / scale20k 崩溃例：PYTHONFAULTHANDLER=1 全程 + WP6 分片带同款环境；单跑×2 + `-n 2`×2 全绿（本机不可复现 2 核 CI 负载形态，归属 CI 负载域，如实披露）。
3. 会签路由：连续 4 遍 5 passed。
4. golden_surface：单跑×2 + `-n 2`×2 全绿。
**状态：完成。** WP6 六分片已收尾；新增 worker 崩溃转储见红灯清单。

## WP5 framer-motion 15 视觉核验
新旅程 `e2e/journeys/j86-framer-motion-toast.journey.ts` + 注册表登记（smoke: false）：
- toast popLayout 全链路（注册/探查真实 UI 流）：进入可见+关闭钮可命中 → 双 toast 堆叠 → 关闭退出（inert 读数如实记录、命中测试不拦截、DOM 移除）→ 剩余 toast 不受影响 → 自动消失路径 → 全程 pageerror/_next chunk 失败零报错。
- not_run 披露：layer-style-panel（exit 死代码）、collapsible-think（无 mock 旅程面）、explorer-progress-panel（无稳定触发面；v15 风险点如实披露）、对话框（无 framer-motion 用点）、floating-chrome（零使用，不适用）。
**状态：完成。** j86 toast 全链路 ×2 一致；typecheck 与 lanes 一致性测试绿。

## WP6 六分片收尾
命令 = `python scripts/backend_test_shards.py --shard N --output <file>` + `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE "@<file>"`；每分片 1 遍；分片 3/4 用 `timeout 3600`（60 分钟帽），其余 `timeout 2400`；`PYTHONFAULTHANDLER=1`（崩溃转储）；后台串行，物理内存 >70% 保持串行。结果表（失败数与失败集）入 PR body 与红灯清单。
**状态：完成。** 六分片有效完成：38104 passed / 18 failed；review 修复 2 项派生物红后最终残余 16，全部具名归属。

## WP7 红灯清单重写
`docs/quality/SHARD_RED_LIST.md` 重写为 b828b3f90 基线实测版（逐分片失败数/失败集/逐项归属；历史版下沉存档）；无归属失败项 = 0。
**状态：完成。** 18 项逐案归属，最终残余 16。

## WP8 回归保护
本波修改的测试文件（test_runtime_chaos_plan_mode.py、j86 journey、test_countersign 等）各再跑一遍，两遍一致。
**状态：完成。** 最终受影响面 101 passed ×2；结构门+鉴权+导入边界 66 passed/1 skipped ×2；j86 8.9s 绿；typecheck exit 0；lanes 19 passed。
