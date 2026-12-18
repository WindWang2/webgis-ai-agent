# LEDGER — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

- 基线：`origin/master @ b828b3f90`（2026-12-16，merge of #2461）。执行时实测无漂移。
- 环境：独立 worktree `../wt-20261217-p2`；venv = 主仓 `.venv`（Python 3.12.15）+ `pip install -r requirements-dev.txt -c requirements.lock`；frontend `pnpm install --frozen-lockfile`。
- 开局三读：master log = b828b3f90（无前移）；open PR **1 个**（#2462 feat/qa-open-api-scenes，特性分支未合并，不影响本波——本波从 origin/master 切出）；open issue 0。红灯清单（12-16 版，基线 314a441fa）全文 + 12-15 波 P1/P2/P4 PR_BODY 与 DECISIONS。

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 1 | 环境准备：worktree @ b828b3f90 + 依赖同步（requirements 仅 7 项 patch 前移入 venv） | `git log -1`、pip/pnpm exit 0 | ✅ | 开局三读 |
| 2 | 开局三读 + WP1 定向复验启动（8 文件单跑，日志 `/tmp/p2-20261217/wp1/`） | — | — | 读数 |
| 3 | WP1 读数：structural_gate **7 passed/1 skipped（b828b3f90 已绿）**；golden_surface 8✅；ws_collab 6✅；chaos 4✅；countersign 5✅；debt_ratchet check **红**（unannotated_defs +3 处 2 文件、dict_str_any 9561>9530） | 单文件定向 | ✅/❌ | WP3 修复 |
| 4 | scale20k 首跑 4 error——**根因 = 执行失误**：WP1 套件运行中误删 `tmp/`（仓库把 pytest basetemp 钉在仓库 tmp/，见 tests/conftest.py:271-277） | 复跑 | ❌→✅ | 重跑 |
| 5 | dict_str_any +34 逐文件归属（314a441fa vs b828b3f90 locate/commit 对账）：ramp_editor 族 +11、workflow_templates +6、approvals_countersign +3、pi_surface_budget_report +9、pi_abi_models +2、session_context_views_schema +3（#2457/#2458/#2459/#2461 系） | git diff + locate 双口径 | ✅ | 具名化 |
| 6 | **WP3 修复**：+34 处 `dict/[str, Any]` → `*[str, object]` 具名化（unified diff 锚定新树新增行，保持各文件大小写风格）+ 3 处补注解（pi_surface_budget_report `_spy` 返回注解、pi_tool_description_budget 两函数 `catalog: "ToolCatalog"` + TYPE_CHECKING import） | measure | dict_str_any 9561→**9526**、unannotated 总量 1871→**1868**、pct 7.2→**7.06** | ruff |
| 7 | ruff 清偿自引入 F401 ×5（`Any` 未用导入，5 文件） | `uvx ruff@0.16.8` | 自引入 0；**剩 1 个 DTZ001 = master 既有（P3 python_exec 测试文件，127cfde21/#2457 带入，非本波引入，不越界修，归属披露）** | 基线下调 |
| 8 | **WP3 基线下调**（只减不增）：`debt_ratchet_baseline.json` 仅 2 键手术改动 dict_str_any 9530→**9526**、unannotated_defs_pct 7.2→**7.06**（首版 json.dumps 整文件重排 2322 行 diff 噪音 → 还原后改 2 行手术编辑，diff=4 行） | `python scripts/debt_ratchet.py check` | **exit 0**（7 规则全 ≤ 基线；frontend_any 335/382、except 352/354、assertless 57/58、god 19/19） | 行为回归 |
| 9 | WP3 行为回归（9 被改文件的测试面）：cartography_ramp_editor 55✅、countersign+workflow_templates 37✅、pi_budget 面 18✅ | 单文件定向 | ✅ | WP4 |
| 10 | **WP4 竞态修复**：`tests/test_runtime_chaos_plan_mode.py` 三处 `all_tasks()-baseline` 即时断言前加模块级 `_await_task_set_convergence`（10s 有界收敛窗，最终断言原文保留不放宽）——根因 = plan_mode sync 工具走 to_thread（CONC-F4 注释自证），取消杀不掉线程，Task 对象待线程返回才在 loop 完成；12-15 分片 5 的 Task-9530/9536 残留即此 | 电池 | chaos 单跑×2 + `-n 2`×2 = **4/4 全绿** | 电池续 |
| 11 | WP4 电池：ws_collab 单跑×2 + `-n 2`×2 全绿；golden_surface 单跑×2 + `-n 2`×2 全绿；scale20k 单跑#2 4 passed (152.75s)；countersign 连续 4 遍（进行中） | `/tmp/p2-20261217/wp4/` | 进行中 | 电池收尾 |
| 12 | **WP5**：j86-framer-motion-toast.journey.ts（popLayout 全链路：进入可见/堆叠/退出 inert 读数+命中测试不拦截/DOM 移除/自动消失/异步 chunk 零报错全程守卫）+ 注册表登记（smoke: false，不改 CI 面） | Playwright mock `--workers=1` | 首跑 toast 全链路绿，仅 chunk 守卫抓到 17 条 mock 档后端/瓦片 `ERR_CONNECTION_REFUSED`（URL 均非 _next/framer）→ 守卫收窄到动画 chunk 失败面 | 复跑 |
| 13 | WP5 复跑：j86 ×2 = **1 passed（8.5s / 12.5s）两遍一致**；`pnpm run typecheck` exit 0；`vitest run tests/e2e-lanes/changed-lanes.test.ts` **19 passed**（注册表↔磁盘一致性锁定测试） | 命令见左 | ✅ | WP4 电池 |
| 14 | WP4 电池收官：chaos 单跑×2+`-n 2`×2、ws_collab 同、golden 同（**各 4/4 绿**）；会签路由**连续 4 遍 5 passed**；scale20k 单跑×2（152.75s/149.68s）+ `-n 2`×2（158.04s/157.11s）全 4 passed | `/tmp/p2-20261217/wp4/` | ✅ 全绿 | WP6 |
| 15 | 验收命令：`pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q` = **59 passed**（20.75s） | 单文件定向 | ✅ | WP6 分片 |
| 16 | **WP6 启动**：六分片串行（分片 3/4 帽 60min、其余 40min；`PYTHONFAULTHANDLER=1`；junitxml 留痕 `/tmp/p2-20261217/shards/`）；并行 WP8 第二遍回归启动 | progress.log | 进行中 | 分片表 |
| 17 | WP6 中断与恢复：shard 1 在 40min 帽 exit 124（约 87%，零 F/E）；应用重启使 shard 2 在 52% 被外部终止，不计有效读数。从 shard 2 恢复，shard 1 以 60min 补跑；3–6 首次因清单未生成 usage exit 4，补清单后串行重跑 | `/tmp/p2-20261217/shards-resume/` | ✅ 六片有效完成 | WP7 |
| 18 | WP7 分片结果：1=3F/6023P、2=6F/6090P、3=1F/5985P、4=2F/5643P、5=1F/8760P、6=5F/5603P；**38104 passed / 18 failed**。14 个相关文件在纯净 b828b3f90 与本波各定向一遍：**10 基线同红 + 2 分片时派生物（review 后已修复）+ 6 分片级未复现，无归属=0** | junitxml + baseline/current-attribution.log | ✅ 红灯清单重写 | 最终 review |
| 19 | worker 崩溃新增转储：shard 1 `test_cap_o05_golden_lexicon_cases` 复现；GC → pydantic json_schema → registry.register → terrain 工具注册。PR_BODY 分片表/证据表/review 回填，风险披露同步 | DECISIONS D4/D7 | ✅ | 提交与 PR |
| 20 | 最终 review 清偿：P3/P4/P5 编号碰撞改号 j86；P6 实际文件重叠实测 merge-tree/cherry-pick 并披露冲突形状；崩溃根因降级为现场；routes/schema 转换移出派生物输入，2 项漂移转绿；最终 debt 9526/9526 | j86 8.9s、drift 2 passed、workflow 34 passed、pi/countersign 13 passed | ✅ 最终验收两遍一致 | 提交 PR |
| 21 | P6 merge probe 解决态闭环：保留 P6 `_format_param_violation` + 采用 P2 `_guardrail_check` 注解；`test_param_description_guardrail` 10 passed、`pi_tool_description_budget.py --check` exit 0 | `/tmp/p2-merge-probe` fe3161aac | ✅ | 提交 PR |
