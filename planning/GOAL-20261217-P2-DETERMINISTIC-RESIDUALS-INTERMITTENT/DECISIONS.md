# DECISIONS — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

## D1 结构性能门：b828b3f90 闸自然绿，本波零键改动；变化键来源 = #2456 显式 bless

- 实测：6 键实测 == 基线**逐字节相等**（BASELINE §二表）；`pytest tests/quality/test_structural_perf_gates.py -q` = 7 passed / 1 skipped。
- 12-15 记录的 +473 差值已在 #2456 内按门禁协议显式清偿：该分支 `3ede9dc0b`（结构性能门基线补做显式抬键）+ `696a8eb21`（schema 字节基线显式重写）bless 了 6 键（2 抬 4 降 + counts，前后值表见 BASELINE §二），P1 自身 Review P3-1 对 bless 口径做过更正披露。
- #2457–#2461 五个合并对喂 schema 的工具说明面**零净增**（实测仍恰等于 bless 值）——无差值可压缩，亦无键需动。
- 本波对 `structural_baselines.json` **零改动**：不抬（无实测超基线）、不下调（下调会把 #2456 刚 bless 的显式披露面再度搅动，而「只减不增」并非「必须减」；零差值下动基线只有噪音价值）。_wp2 注：本波纪律允许按键上调，但前提（实测>基线）不成立。_

## D2 Debt Ratchet +31 的归属与清偿形状

- `debt_ratchet.py check` @ b828b3f90 报两类：`unannotated_defs`（pi_surface_budget_report.py 1>0、scripts/pi_tool_description_budget.py 2>0、总量 1871>1870）+ `dict_str_any`（9561>9530）。
- 归属（`git diff 314a441fa b828b3f90 -U0` 锚定 + locate 双口径对账，净 +23 行级/+34 处级闭合）：

| 文件 | Δ | 引入合并 |
|---|---|---|
| app/services/chat/pi_surface_budget_report.py | +9 | #2459（a64c38da6，ADR-0347） |
| app/api/routes/workflow_templates.py | +6 | #2458（P4 会签波） |
| app/schemas/ramp_editor_schema.py | +4 | #2458 |
| app/services/cartography_ramp_editor/ramps.py | +4 | #2458 |
| app/services/workflow_runtime/approvals_countersign.py | +3 | #2458 |
| app/schemas/session_context_views_schema.py | +3 | #2459（a64c38da6） |
| app/api/routes/ramp_editor.py | +2 | #2458 |
| app/services/chat/pi_abi_models.py | +2 | a8f5401b7 |
| app/services/cartography_ramp_editor/classify.py | +1 | #2458 |

- 清偿形状（P1 #2456 先例：`dict[str, object]` 具名化）：34 处注解级替换（最终落在 classify/ramps、pi_abi_models、pi_surface_budget_report、approvals_countersign、workflow_runtime compare/templates 共 7 个 app 文件；pi_abi_models.py 为小写风格 `dict[str, object]`），运行时零语义变化（pydantic v2 下 `object` 与 `Any` 验证/序列化同形，静态面强制显式收窄）；另 3 处补注解（`_spy` 返回注解、脚本两函数 `catalog: "ToolCatalog"` + TYPE_CHECKING 导入）。
- 效果：dict_str_any 9561→**9526**（低于旧基线 9530）、unannotated 总量 1871→**1868**、pct 7.2→**7.06**；基线手术下调两键（**9530→9526、7.2→7.06**，只减不增），其余 5 规则未动（frontend_any 335/382、except 352/354、assertless 57/58、god 19/19 本就低于基线，不跟随下调——基线编辑最小面）。
- 首版用 `json.dumps` 重写基线文件造成 2322 行 diff 噪音 → **还原后改 2 行手术编辑**（最终 diff 4 行）。

## D3 取消收敛竞态：有界收敛窗（只改测试、断言不放宽）

- 根因：`plan_mode` sync 工具经 `asyncio.to_thread` 派发（`app/services/plan_mode.py:1277` CONC-F4 注释自证 no deadline）；取消传播真实发生，但 to_thread Task 要等底层线程返回才在 loop 上完成——分片负载下线程峰值拖慢回收，12-15 分片 5 的 Task-9530/9536 残留闪红即此。
- 修复：`tests/test_runtime_chaos_plan_mode.py` 模块级 `_await_task_set_convergence(baseline, timeout_s=10)`，三处同类断言（mid_wave / drain / convergence-write 变体）断言前过收敛窗；窗满仍残留由**原断言原文**以完整残留集报错。「终将回基线」本就是断言 (d) 的语义，修复把瞬时口径纠正为有界收敛口径——不是 retries、不是 skip、不是阈值放宽。
- 验证：修复后单跑 ×2 + `-n 2` ×2 = 4/4 全绿。

## D4 worker 崩溃：取得 GC / pydantic 注册期现场，根因未定

- 形态（12-16 版清单）：ws_collab（`node down: Not properly terminated`）与 scale_20k（`Fatal Python error: Segmentation fault`，栈顶 matching.py:_score_pair 纯 Python 行、下层 C）均为进程级崩溃。
- 本波 shard 1 的 60min 补跑复现 1 次 worker 崩溃（`test_cap_o05_golden_lexicon_cases`），逐线程转储现场为：`Current thread` 处于 **Garbage-collecting**，栈经 `pydantic/json_schema.py:generate_inner` → `app/tools/registry.py:700 register` → `terrain_analysis.py:1355 register_terrain_tools` → 测试 `_registry`。这只定位崩溃现场，**没有原生 backtrace/core dump/受控复现，不能认定 GC/pydantic C 边界就是根因**。
- 该文件在本波与纯净基线的定向归属运行均绿；6 个分片级未复现项统一降级为「疑似负载/顺序相关」，不声称已证明负载根因。不虚构根治、不以 retries 掩盖；注册域后续需用原生转储与受控复现治理，本波不改 registry/工具产品代码。
- 本机 ws_collab 与 scale_20k 单跑、`-n 2` 各两遍全绿，旧两例未复现；新转储与旧形态分开记账。

## D5 framer-motion 15 视觉核验：j86 旅程 + 逐面结论表

| 界面 | framer-motion 用点 | 检查项 | 结果 |
|---|---|---|---|
| toast（`components/ui/toast.tsx`） | AnimatePresence **popLayout** + `layout` + exit 滑出 | 进入动画结束可见且关闭钮可命中；双 toast 堆叠；关闭退出：命中测试不拦截 + DOM 移除；无操作自动消失（3s store 超时）；v15 异步 layout chunk 全程零报错 | **passed（×2 一致，8.5s/12.5s lane；最终 j86 8.9s）**——`pnpm exec playwright test --project=journeys -g j86 --workers=1` |
| layer-style-panel（抽屉） | `motion.div` 根 + `exit` prop | 退出动画行为 | **not_run（不适用）**：全文件无 AnimatePresence 包裹，exit 是死代码（卸载走 PanelErrorBoundary 硬卸载）——v15 退出行为变更对此面无作用对象，无可核验路径 |
| collapsible-think（聊天思考手风琴） | AnimatePresence sync + exit height | 收起动画与不拦截 | **not_run**：思考块在 mock 旅程无触发面（e2e 无任何 journey 断言 think 块）；vitest mock 已覆盖逻辑面（`collapsible-think.test.tsx`） |
| explorer-progress-panel（任务卡 popLayout） | AnimatePresence popLayout + `layout` + exit | 退出与弹出 | **not_run（风险披露）**：依赖长流程任务卡，mock 旅程无稳定触发面；v15 风险点 = TaskCard 未 forwardRef（popLayout 拿不到 DOM 节点）——如实披露，不虚构绿 |
| 对话框 | （无 framer-motion 用点） | — | **不适用**：仓库对话框组件零 framer-motion 依赖 |
| floating-chrome（地图悬浮件） | （零使用，注释明示刻意原生实现） | — | **不适用** |

- 全局结论：v15 无 API 移除/改名；仓库无 LazyMotion/motion.create/useAnimate/手势面；`optimizePackageImports` 含 framer-motion；React 19.3.1 peer 满足。运行时面唯一真实消费 = toast（全链路绿）；exit 惯性面（layer-style-panel）为死代码。
- 旅程设计：`smoke: false`（不改 CI PR 冒烟面），命中测试断言双路径合法（退出中 inert 不可命中 / 退出后已移除），inert 属性读数如实记录不硬断言（退出过快时属性随 DOM 移除消失，由命中测试兜底）。
- chunk 守卫口径：首跑抓到 17 条 `ERR_CONNECTION_REFUSED` console 噪音（mock 档未 stub 的后端/瓦片连接，URL 均非 _next/framer）→ 守卫收窄为「pageerror 全量 + motion/chunk 相关 console 项 + _next/framer 网络失败」，拒绝项逐条记录在案（首跑证据 trace.zip 留存 test-results）。

## D7 执行中断后的六分片恢复口径

- 应用重启导致原后台进程在 shard 2 的 52% 处被外部终止（shard 1 已按 40min 帽正常 exit 124，进度约 87%，零 F/E）。工作树改动与 `/tmp/p2-20261217/` 证据完好；`origin/master` 仍为 `b828b3f90`，无漂移。
- 保留原日志，不把中断遍当作有效读数；从 shard 2 起串行恢复，命令、清单、`PYTHONFAULTHANDLER=1` 与原口径完全一致，新日志/junitxml 落 `/tmp/p2-20261217/shards-resume/`。
- shards 3/4 帽 60min；shard 2/5/6 帽 40min，若截断则以 60min 补跑并双份留痕；shard 1 以 60min 补跑。**有 summary 的失败集不以重跑掩盖**；中断遍观测到的 3 个 F 在恢复遍取得具体用例后再归属。
- 恢复脚本首次执行时 shard 3–6 的目标清单尚未生成，四者立即 usage exit 4（不是测试结果，原日志保留）；已补生成清单，并在 shard 1 补跑结束后串行重跑 3–6。shard 2 有效读数 = 6 failed / 6090 passed / 24 skipped / 1 xfailed（21:22），失败集见红灯清单归属节。
- 完整构建仍为 0；除六分片外全部为定向验证，并行度 ≤2。

## D6 ruff DTZ001（P3 占用文件）：归属披露，不越界修

- `ruff check app/ tests/ main.py manage.py`（0.16.8）在**纯净 b828b3f90 上即红 1 项**：`tests/unit/python_exec/test_runs_orchestration.py:314 DTZ001`（`datetime(2026,12,16,0,0,i)` 无 tzinfo），由 127cfde21（#2457，P3 ADR-0345 波）带入；P3 当时验证口径是「涉改 Python 全绿」（逐文件），全仓命令未覆盖。
- 该文件属本波 P3 占用面（python_exec 文件），越界即不合格 → 不修，红灯清单与 PR body 如实归属 P3；本波自引入 ruff 面为 0（5 个 F401 已清偿）。
