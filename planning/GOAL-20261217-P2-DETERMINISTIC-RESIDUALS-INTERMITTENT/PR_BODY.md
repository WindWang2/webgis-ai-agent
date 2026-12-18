# PR: p2(GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT): 确定性残余与间歇失败清零（结构性能基线、Debt Ratchet、取消收敛竞态）+ 会签/golden 复验 + framer-motion 15 视觉核验 + 六分片收尾与红灯清单

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT（P2 基础完善波，`/goal-loop` 模式）
- Baseline：`origin/master @ b828b3f90`（2026-12-16，merge of #2461；执行时实测无前移）
- Dedup：开局 open PR 1 个（#2462）；收尾已并行出现 #2463–#2466。文件所有权见 `DEDUP_MATRIX.md`：已扫描 P1–P6：P3 占 j82/j83、P4 占 j84、P5 占 j85，本波 journey 改号 j86；P6 实际分支另改 `pi_surface_budget_report.py` / `pi_tool_description_budget.py`，本波仅注解级小 hunk，合并兼容性与冲突解决顺序已实测披露。

## 根因与证据（Problem Evidence）

红灯清单（12-16 版，基线 `314a441fa`）在 #2456–#2461 五个合并后的 b828b3f90 上逐项定向复验，实证出四类残余并逐项处置：

1. **Debt Ratchet 仍红（确定性，本波清偿）**：`debt_ratchet.py check` 报 unannotated_defs +3（`app/services/chat/pi_surface_budget_report.py:214`、`scripts/pi_tool_description_budget.py:43/63`，#2459 a64c38da6 带入）与 `dict_str_any 9561 > 9530`。git 对账（`git diff 314a441fa b828b3f90 -U0` 锚定 + locate 双口径）把 +34 逐文件闭合到 #2457/#2458/#2459 合并及 a8f5401b7 的 9 文件（ramp_editor 族 +11、workflow_templates +6、approvals_countersign +3、pi_surface_budget_report +9、pi_abi_models +2、session_context_views_schema +3）。最终清偿落在 7 个 app 文件，避开 routes/schema 派生物输入；本波按任务书收敛而非重钉。
2. **取消收敛竞态（负载型，本波根治）**：`test_f6_cancel_mid_wave…` 在分片负载下以 `asyncio.all_tasks()-baseline` 残留 2 个 to_thread pending task 闪红——`app/services/plan_mode.py:1277` CONC-F4 注释自证 sync 工具走 `asyncio.to_thread`（no deadline），取消传播真实发生但 Task 要等底层线程返回才在 loop 完成；测试在 `await exec_task` 后瞬时断言。
3. **结构性能门（12-15 记「需 #2446 域显式抬基线」）**：b828b3f90 实测 6 键 == 基线**逐字节相等**，闸自然绿——#2456（P1）分支 `3ede9dc0b`/`696a8eb21` 已按门禁协议显式 bless 6 键（2 抬 4 降，其 PR Review P3-1 全披露）；#2457–#2461 对工具说明面**零净增**。本波对 `structural_baselines.json` 零改动（无差值可压缩、无键需动）。
4. **worker 崩溃（旧两例未复现，新增一例已抓转储）**：ws_collab 与 scale_20k 定向单跑/`-n 2` 各两遍绿；本波 shard 1 的 60min 补跑复现 `test_cap_o05_golden_lexicon_cases` worker 崩溃，faulthandler 崩溃现场为 **GC → pydantic JSON Schema → registry.register → terrain 工具注册**（根因未定，需原生 backtrace/受控复现），与旧 matching/C 形态分开归属（详见下表与红灯清单）。
5. **golden_surface / 会签路由（复验）**：golden_surface 12-15 隔离修复在 b828b3f90 有效（单跑 ×2 + `-n 2` ×2 全绿）；会签路由测试连续 4 遍 5 passed（12-15 P4 review P3 的「4 跑 1 失」未复现）。
6. **ruff master 既有红（归属披露）**：`ruff check app/ tests/ main.py manage.py`（0.16.8）在纯净 b828b3f90 即有 1 个 DTZ001（`tests/unit/python_exec/test_runs_orchestration.py:314`，127cfde21/#2457 P3 波带入；P3 当时验证口径为逐文件）。该文件属本波 P3 占用面，不越界修——红灯清单归属 P3（DECISIONS D6）。

## 改动清单（Architecture & Files）

- **WP3 Debt Ratchet**（注解级，运行时零语义变化）：
  - 修改：`app/services/cartography_ramp_editor/{classify,ramps}.py`、`app/services/chat/{pi_abi_models,pi_surface_budget_report}.py`、`app/services/workflow_runtime/{approvals_countersign,compare,templates}.py`——34 处 `Dict[str, Any]`/`dict[str, Any]` → `Dict[str, object]`/`dict[str, object]` 具名化（保持各文件大小写风格；pydantic v2 下 `object` 与 `Any` 验证/序列化同形；review 后将 routes/schema 转换移出派生物输入）+ 未用 `Any` 导入 ×5 清偿 + `_spy` 补返回注解。
  - 修改：`scripts/pi_tool_description_budget.py`——两函数 `catalog: "ToolCatalog"` 注解 + TYPE_CHECKING 导入。
  - 修改：`scripts/debt_ratchet_baseline.json`——**只减不增**两键手术下调：`dict_str_any` 9530→**9526**、`unannotated_defs_pct` 7.2→**7.06**（其余 5 规则不动；diff 仅 4 行）。
- **WP4 取消收敛竞态**：修改 `tests/test_runtime_chaos_plan_mode.py`——模块级 `_await_task_set_convergence(baseline, timeout_s=10)`，三处同类断言前过有界收敛窗；**最终断言原文保留**（窗满仍残留即以完整残留集报错）——不是 retries/skip/阈值放宽。
- **WP5 framer-motion 15 视觉核验**：新增 `frontend/e2e/journeys/j86-framer-motion-toast.journey.ts`（toast popLayout 全链路：进入可见+关闭钮可命中 → 双 toast 堆叠 → 退出 inert 读数 + 命中测试不拦截 + DOM 移除 → 无操作自动消失 → 全程 pageerror/_next chunk 失败守卫）+ `frontend/e2e/helpers/registry.ts` 登记（**smoke: false**，不改 CI PR 冒烟面）。
- 新增：`planning/GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 修改：`docs/quality/SHARD_RED_LIST.md`（WP7 重写为 b828b3f90 基线实测版，历史版下沉存档）

## 红灯清单对账表（12-16 版 → 本波）

| 12-16 版清单项 | 归属（12-16 版） | 本波处置 | 当前状态 |
|---|---|---|---|
| structural_perf multi_domain_turn（39,940>39,467） | #2446 域 | 无需动：#2456 已显式 bless 6 键，b828b3f90 实测==基线逐字节 | **绿（跨波清偿确认）** |
| debt_ratchet checked_in_baseline | P1 残余 | 本波清偿：+34 具名化 + 3 注解 → check exit 0；基线下调 9530→9526 / 7.2→7.06 | **绿（本波修复）** |
| ws_collab_reauth worker 崩溃 | 负载型间歇 | faulthandler 守卫 + 单跑×2/`-n 2`×2 绿；归属 CI 负载域如实披露 | 间歇（定向稳定绿） |
| chaos F6 取消收敛竞态 | 负载型间歇 | **本波根治**（有界收敛窗）→ 4/4 绿 | **绿（本波修复）** |
| scale_20k worker 段错误 | 负载型间歇 | faulthandler 守卫 + 单跑×2/`-n 2`×2 绿；归属 CI 负载域如实披露 | 间歇（定向稳定绿） |
| golden_surface 间歇 | 已隔离（12-15） | 复验：单跑×2 + `-n 2`×2 全绿 | **绿（复验确认）** |
| 会签路由测试竞争（P4 披露） | P4 披露 | 连续 4 遍 5 passed | **绿（复验确认）** |
| 分片 3/4 未跑完（40min 帽 97%） | 未跑完标注 | 本波 60min 帽跑完（见下表） | 本波收尾 |

## 六分片结果表（b828b3f90 + 本波 diff；`-n 2` 对齐 CI 实效并行度；分片 3/4 帽 60min）

| 分片 | 模块 | 结果 | 失败数 | 归属 |
|---|---|---|---|---|
| 1 | 502 | 3 failed / 6023 passed / 24 skipped（43:30，60min 补跑） | 3 | 基线同红 2 + worker 崩溃 1（现场 GC/pydantic 注册期，根因未定） |
| 2 | 502 | 6 failed / 6090 passed / 24 skipped / 1 xfailed（21:22） | 6 | 基线同红 3 + 分片时派生物 2（review 后已修复）+ 分片级未复现 3 |
| 3 | 502 | 1 failed / 5985 passed / 34 skipped（24:51） | 1 | 基线同红 1（session fork merge） |
| 4 | 502 | 2 failed / 5643 passed / 47 skipped（25:29） | 2 | 基线同红 1 + 分片时派生物 1（review 后已修复） |
| 5 | 501 | 1 failed / 8760 passed / 49 skipped（39:10） | 1 | 基线同红 1（ADR section） |
| 6 | 501 | 5 failed / 5603 passed / 23 skipped / 5 xfailed（22:30） | 5 | 基线同红/前置红 3 + 分片级未复现 2 |
| **合计** | **3010** | **38104 passed / 18 failed** | **18** | **10 基线同红 + 2 分片时派生物（review 后已修复）+ 6 分片级未复现；最终残余 16，无归属 = 0** |

- 失败集逐案归属见 `docs/quality/SHARD_RED_LIST.md` §二。14 个相关文件在纯净 `b828b3f90` 与本波工作树各定向复跑一遍：**10 个基线同红、2 个分片时派生物指纹、6 个两棵树定向均未复现**。review 后已将注解转换移出 routes/schema 输入，2 个派生物失败定向复跑 2 passed；P1 派生物零改动。
- **worker 崩溃新增转储**：shard 1 复现 1 次，`Current thread` 崩溃现场为 **Garbage-collecting** → `pydantic/json_schema.py:generate_inner` → `registry.register` → terrain 工具注册；与旧 matching/C 崩溃形态分开记账；根因未定，不以重跑掩盖。
- 应用重启中断遍不计有效读数；恢复后六片均有 junitxml。原始证据 `/tmp/p2-20261217/shards-resume/`。

## framer-motion 15 冒烟结果表（j86，mock 档 --workers=1，×2 一致）

| 界面 | framer-motion 用点 | 检查项 | 结果 |
|---|---|---|---|
| toast（ui/toast.tsx） | AnimatePresence **popLayout** + `layout` + exit | 进入可见+关闭钮可命中；堆叠；退出不拦截命中 + DOM 移除；自动消失；异步 layout chunk 零报错 | **passed ×2**（8.5s / 12.5s） |
| layer-style-panel（抽屉） | motion.div + exit | 退出行为 | **not_run（不适用）**：全文件无 AnimatePresence，exit 为死代码，v15 退出变更无作用对象 |
| collapsible-think | AnimatePresence sync + exit height | 收起动画 | **not_run**：思考块无 mock 旅程触发面（vitest mock 覆盖逻辑面） |
| explorer-progress-panel | popLayout + TaskCard 未 forwardRef | 退出与弹出 | **not_run（风险披露）**：无稳定触发面；v15 风险点如实披露 |
| 对话框 | 无用点 | — | **不适用** |
| floating-chrome | 零使用（刻意原生） | — | **不适用** |

- 全局：v15 无 API 移除/改名；React 19.3.1 peer 满足；首跑抓到的 17 条 `ERR_CONNECTION_REFUSED` console 噪音逐条核对 URL 均非 `_next`/framer（mock 档未 stub 的后端/瓦片连接），chunk 守卫收窄口径记录于 journey 注释与 DECISIONS D5。

## 验证命令与输出摘要（Test Evidence）

均在 `origin/master b828b3f90 + 本波 diff` 工作树执行（`PYTHONFAULTHANDLER=1`；日志留痕 `/tmp/p2-20261217/`）；关键项按任务书跑两遍。

| # | 命令 | 结果 |
|---|---|---|
| 1 | `python scripts/debt_ratchet.py check`（×2：WP3 后 + WP8 收尾） | **exit 0** ×2（7 规则全 ≤ 基线：dict_str_any 9526/9526、unannotated 1868/1868、pct 7.06/7.06、except 352/354、frontend_any 335/382、assertless 57/58、god 19/19） |
| 2 | `python -m pytest tests/quality/test_structural_perf_gates.py -q --no-cov`（×2） | **7 passed, 1 skipped** ×2（6 键实测==基线逐字节） |
| 3 | `python -m pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q`；终验合并结构门再跑 | **59 passed**（20.75s）；合并结构门终验 **66 passed / 1 skipped**（22.31s） |
| 4 | `python -m pytest tests/test_runtime_chaos_plan_mode.py -q` 单跑 ×2 + `-n 2 --dist loadfile` ×2 | **4 passed ×4**（4.65/4.64s；6.76/6.91s） |
| 5 | `python -m pytest tests/unit/test_ws_collab_reauth.py -q` 单跑 ×2 + `-n 2` ×2 | **6 passed ×4**（5.82/5.82s；8.53/7.98s） |
| 6 | `python -m pytest tests/unit/data_fusion_authoring/test_scale.py -q` 单跑 ×2 + `-n 2` ×2 | **4 passed ×4**（152.75/149.68s；158.04/157.11s） |
| 7 | `python -m pytest tests/unit/test_pi_surface_metrics.py -q`（golden_surface）单跑 ×2 + `-n 2` ×2 | **8 passed ×4**（11.11/11.24s；14.97/14.59s） |
| 8 | `python -m pytest tests/unit/workflow_runtime/test_countersign_workflow_routes.py -q` **连续 4 遍** | **5 passed ×4**（5.76/5.93/6.42/7.07s）——12-15 波「4 跑 1 失」未复现 |
| 9 | WP3 行为回归：cartography_ramp_editor 面（55）、countersign+workflow_templates 面（37）、pi_budget 面（18）、session_context_views 面 | **全绿 ×2**（WP3 后 + WP8 收尾：55×2、37×2 = 123.80s/184.08s、18×2） |
| 10 | `ruff check app/ tests/ main.py manage.py`（0.16.8） | 1 error = **master 既有** P3 域 DTZ001（`tests/unit/python_exec/test_runs_orchestration.py:314`，`git show b828b3f90` 该行逐字节相同，127cfde21/#2457 带入；不越界修，D6）；**本波改动文件单独检查 0**（自引入 5×F401 已清偿） |
| 11 | `pnpm exec playwright test --project=journeys -g j86 --workers=1`（mock） | **1 passed ×2**（8.5s / 12.5s；选择器修复后 9.2s 绿；最终 j86 改号后 8.9s 绿） |
| 12 | `pnpm run typecheck` | **exit 0** |
| 13 | `pnpm exec vitest run tests/e2e-lanes/changed-lanes.test.ts` | **19 passed**（journey 注册表↔磁盘一致性锁定） |
| 14 | 六分片收尾（`-n 2 --dist loadfile` + `--timeout=180 --timeout-method=thread` + junitxml） | 见上方「六分片结果表」 |

## Review 意见与清偿（Independent Review）

独立只读对抗 review 两轮：初审 P0×0/P1×0/P2×0/P3×6；最终分片归属复审提出 P1×2/P2×2/P3×1，均已清偿或实测披露：P3/P4/P5 编号碰撞改号 j86；P6 实际预算文件重叠通过 merge-tree/cherry-pick 确认仅一处签名冲突，解决后 `test_param_description_guardrail` 10 passed、budget --check exit 0，并给出合并顺序；GC/pydantic 根因表述降级为崩溃现场；routes/schema 转换移出派生物输入，2 项漂移定向转绿；计划/账本状态补齐。最终残余 16 项全部具名归属。详见 `planning/GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT/REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：app/ 侧改动全部为**注解级**（`Any`→`object` 具名化 + 函数注解补齐），运行时零语义变化（pydantic v2 同形验证/序列化；行为回归 55+37+18 passed ×2）；测试侧改动不弱化任何断言（有界收敛窗 + 原断言保留）；基线文件只减不增（2 键下调，前后值在案）；前端零产品代码改动（新增 journey + 注册表行，smoke: false 不进 CI 冒烟面）。
- 回滚开关：无 flag；可按 `test(debt)` / `test(stability)` / `test(frontend)` / `chore(debt-baseline)` / `docs(redlist)` 逐提交 revert。
- 残余风险：① shard 1 新增 worker 崩溃现场位于 GC/pydantic 注册期（根因未定），工具注册域后续需用该转储治理，本波不改 registry 产品代码；② 分片时确有 2 项派生物指纹漂移；review 后已把注解转换移出 routes/schema 输入，两项定向复跑转绿，无需 P1 再生；③ explorer-progress-panel 的 TaskCard 未 forwardRef 是 v15 popLayout 潜在风险点（not_run 如实披露）；④ P3 域 DTZ001 master 既有红未清偿（越界不修）。六分片 18 个失败全部具名归属；review 后最终残余 16，见红灯清单。

## Out of Scope

- 不改 P1 分诊脚本/MASTER_CI_STATUS/main.py CORS 段/派生文件/CHANGELOG/.goal-loop-ledger；不改 P3 python_exec 文件与 python-workbench 前端；不改 P4 pi_turn_closing*/pi_post_dispatch/gis_harness/tool_map_product.py/地图桥接/frontend/components/map/**；不改 P5 评估文件；不改 P6 任务书列明的 tool_catalog/session_fork/pi_doctor。P6 实际分支另改 `pi_surface_budget_report.py` / `pi_tool_description_budget.py`：本波仅注解级 hunk，已用 `git merge-tree` 与 cherry-pick 实测，报告文件自动合并、脚本仅 `_guardrail_check` 签名一处冲突，保留 P6 新函数并采用 P2 注解即可；合并顺序建议 P6 先、P2 后。
- 不合并本 PR、不等线上 CI（仓库纪律）；分片 3/4 的 60 分钟帽为本地执行口径（CI 不等）。

---
字段核对清单（docs/dev/pr-body-template.md 自校验）：标题含 type/goal-id ✓；来源可追溯（任务书 + baseline sha + Dedup）✓；根因与证据含 file:line ✓；改动清单新增/修改文件齐全 ✓；验证命令可原样复跑含输出摘要与两遍一致 ✓；Review 意见与清偿 ✓；风险与回滚 ✓；Out of Scope 逐条含归属 ✓
