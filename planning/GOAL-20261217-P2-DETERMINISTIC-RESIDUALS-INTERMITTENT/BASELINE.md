# BASELINE — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

- **基线**：`origin/master @ b828b3f90`（2026-12-16，merge of #2461）。执行时实测无漂移（`git log origin/master --first-parent -1` = b828b3f90）。
- **环境**：独立 worktree `../wt-20261217-p2`；venv = 主仓 `.venv`（Python 3.12.15）+ `pip install -r requirements-dev.txt -c requirements.lock`（相对 314a441fa 仅 7 项 patch/minor 前移：cuda-pathfinder/fastapi/filelock/multidict/platformdirs/pyyaml/urllib3）；frontend `pnpm install --frozen-lockfile` exit 0（framer-motion 15.0.2 + motion-dom 15.0.2）。
- **开局三读**：master log 头 = b828b3f90（无前移，已核对事实免复核）；`gh pr list --state open` = **1**（#2462 `feat/qa-open-api-scenes`，qa-openapi 特性分支未合并——任务书写作时为 0，该分支不在 origin/master，本波从 origin/master 切出故零交集）；`gh issue list --state open` = 0。
- **命令口径**：单文件定向 `pytest <file> -q --no-cov -p no:cacheprovider`；`-n 2` 即追加 `-n 2 --dist loadfile`；全部单命令 10 分钟帽（scale20k 152s 内完成）。分片口径见 PLAN §WP6。

## 一、WP1 红灯清单对账（12-16 版 → b828b3f90 当前状态）

方法：12-16 版清单的 7 个失败/未跑完项逐一在本分支**单文件定向复跑**（每项 1–4 遍，命令与读数见 LEDGER / `/tmp/p2-20261217/`），再按本波修复情况归类：

| # | 12-16 版清单项（基线 314a441fa） | 归属（12-16 版） | b828b3f90 定向复验 | 本波处置 | 当前状态 |
|---|---|---|---|---|---|
| 1 | `tests/quality/test_structural_perf_gates.py::test_context_schema_bytes_gate[multi_domain_turn]`（39,940 > 39,467） | #2446 域（需显式抬基线） | **7 passed / 1 skipped**；6 键实测 == 基线逐字节相等（见 §二） | 无需改动：#2456（P1）已按门禁协议显式重写 6 键（DEC-4 全披露）；#2457–#2461 零净增 | **绿（跨波清偿确认）** |
| 2 | `tests/unit/test_debt_ratchet.py::TestCheckGate::test_checked_in_baseline_passes` | P1（残余） | 单跑 1 failed / 62 passed；`debt_ratchet.py check` 红：unannotated_defs +3（2 新文件）、dict_str_any 9561 > 9530（+31，real reading +34/−3 vs 314a441fa） | **本波清偿**：34 处具名化 + 3 处补注解 → check exit 0；基线下调 9530→9526、pct 7.2→7.06 | **绿（本波修复）** |
| 3 | `tests/unit/test_ws_collab_reauth.py::test_disabled_account_closes_on_periodic_reauth`（分片 worker 崩溃） | 负载型间歇 | 单跑 6 passed ×2；`-n 2` 6 passed ×2（本机 16 核/62GB 无法复现 2 核 CI 负载形态） | 见 §三.1（诊断手段 + 归属） | 间歇（单跑/`-n 2` 稳定绿） |
| 4 | `tests/test_runtime_chaos_plan_mode.py::test_f6_cancel_mid_wave_cancels_pending_tasks_and_converges_status`（取消收敛竞态） | 负载型间歇 | 修复前单跑 4 passed（绿但竞态在分片负载显形）；**本波修复**后单跑 ×2 + `-n 2` ×2 = 4/4 绿 | **本波修复**：三处断言前加 10s 有界收敛窗（断言原文保留），根因 = to_thread Task 待线程返回（§三.2） | **绿（本波修复）** |
| 5 | `tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time`（分片 worker 段错误） | 负载型间歇 | 单跑 4 passed ×2（152.75s / ~150s）；`-n 2` ×2 见 WP4 电池 | 见 §三.1（faulthandler 守卫分片） | 间歇（单跑/`-n 2` 稳定绿） |
| 6 | golden_surface 间歇（12-15 已隔离修复） | 已隔离 | 单跑 8 passed ×2；`-n 2` 8 passed ×2 | 复验通过，无需再动 | **绿（复验确认）** |
| 7 | 分片 3 / 4 未跑完（40 分钟帽 97%） | 未跑完标注 | 本波 WP6：60 分钟帽重跑 | 见 WP6 结果表 | 本波收尾 |
| 8 | 会签路由测试偶发竞争（12-15 P4 review P3，4 跑 1 失） | P4 披露 | 连续 4 遍 5 passed（本波） | 复验通过 | **绿（复验确认）** |

**对账结论**：12-16 版清单 7 项 = 本波修复 2（debt_ratchet、取消竞态）+ 跨波已清偿确认 1（structural_perf，#2456 显式抬基线）+ 复验确认 2（golden_surface、会签路由）+ 负载型间歇 2（ws_collab、scale20k，单跑/`-n 2` 稳定绿，诊断与归属见 §三）+ 未跑完 2 片（本波 WP6 收尾）。

## 二、WP2 结构性能门（b828b3f90 实测；闸绿，本波零键改动）

`pytest tests/quality/test_structural_perf_gates.py -q --no-cov` → **7 passed, 1 skipped**（skipped = record mode）。逐键实测（实测脚本复刻 fixture 口径：重置三 registry → `init_tools` → `ToolCatalog.select_schemas`）：

| 键 | 实测 | 基线 | 差 |
|---|---|---|---|
| context_chars_no_domain_first_turn | 19,974 | 19,974 | 0 |
| context_chars_network_turn | 34,448 | 34,448 | 0 |
| context_chars_multi_domain_turn | 40,158 | 40,158 | 0 |
| schema_count_no_domain_first_turn | 33 | 33 | 0 |
| schema_count_network_turn | 48 | 48 | 0 |
| schema_count_multi_domain_turn | 56 | 56 | 0 |

**变化键来源说明（贴前后值）**：基线文件相对 314a441fa 的全部 6 键变化都发生在 #2456（P1 波）分支内，非本波改动：

| 键 | 314a441fa | b828b3f90 | Δ | 来源提交 |
|---|---|---|---|---|
| context_chars_multi_domain_turn | 39,467 | 40,158 | **+691** | #2456 分支 `3ede9dc0b`（结构性能门基线补做显式抬键）+ `696a8eb21`（schema 字节基线显式重写）；内容 = 12-15 已逐字节归属的 #2446 qa 视觉说明文本（switch_base_layer +389 / update_layer_appearance +84，见 12-15 波 BASELINE §二.3）+ #2446 新增 3 个 qa 工具的说明面（P1 PR_BODY WP7/Review P3-1 全披露） |
| context_chars_network_turn | 35,755 | 34,448 | **−1,307** | 同上两提交；同源 finalize_display 描述收紧（P1 Review P3-1「下调 4 键同源 finalize_display 描述收紧」） |
| context_chars_no_domain_first_turn | 20,195 | 19,974 | **−221** | 同上 |
| schema_count_multi_domain_turn | 52 | 56 | **+4** | 同上（#2446 +3 qa 工具等） |
| schema_count_network_turn | 50 | 48 | **−2** | 同上 |
| schema_count_no_domain_first_turn | 34 | 33 | **−1** | 同上 |

**本波结论**：#2457–#2461 五个合并对喂 schema 的工具说明面**零净增**（实测 == #2456 bless 值逐字节相等），结构性能门在本基线自然绿；本波对 `tests/quality/structural_baselines.json` **零改动**（无键上调、无键下调），「基线每个变化键都有来源说明」由上表 + #2456 自身 DEC-4 共同闭合。

## 三、WP4 负载型间歇：诊断与归属

### 1. xdist worker 崩溃 ×2（ws_collab_reauth 分片 1、scale_20k 分片 6）

- **形态**（12-16 版清单原文）：分片 1 `worker 'gw1' crashed while running` / `node down: Not properly terminated`（进程级崩溃非断言失败）；分片 6 `Fatal Python error: Segmentation fault`，栈顶 `app/services/data_fusion_authoring/matching.py:_score_pair`（纯 Python 行、下层 C 调用）。
- **本波定位手段**：单跑与 `-n 2` 全部带 `PYTHONFAULTHANDLER=1`；WP6 六分片跑 likewise——若在分片负载下复现，faulthandler 会把段错误线程的 Python 栈打入 stderr（分片日志留痕 `/tmp/p2-20261217/shards/`）。
- **本机不可复现口径**：崩溃形态与 2 核 CI runner 的负载/内存峰值相关（本机 16 核 / 62GB，`-n 2` 时内存占用 <20%）；两例在单跑与 `-n 2` 下各两遍全绿（WP4 电池），与 12-16 版「单跑绿」口径一致。归**负载型间歇**（CI 负载域），不虚构根治，不以 retries 掩盖；WP6 六分片即本波的最大负载复现窗口。
- **scale_20k 补充定位**（代码审读）：崩溃点 `_score_pair` 之下的 C 边界为线程池内 numpy/rapidfuzz 族可调用（同 12-12 波 V2 披露的「线程池 C 可调用段错误」同族）；该文件测试自身 4 passed 且算法比值断言无退化，无测试面可修——处置 = 诊断手段 + 如实归属。

### 2. 取消收敛竞态（chaos F6，本波根治）

- **根因链**：`plan_mode` 的 sync 工具经 `asyncio.to_thread` 派发（`app/services/plan_mode.py:1277` CONC-F4 注释自证「Sync tools run via to_thread with no deadline」）。取消外层 task 时兄弟协程真实被取消，但 to_thread 的 Task 要等底层线程函数返回后才在 loop 上完成；12-15 分片 5 在高负载下线程峰值拖慢回收 → 断言 (d) `asyncio.all_tasks() - baseline == set()` 在 `await exec_task` 后**瞬时**断言时残留 2 个 to_thread pending task（Task-9530/9536）→ 闪红。
- **修复（只改测试，不改产品、不弱化断言）**：模块级 `_await_task_set_convergence(baseline, timeout_s=10)`——三处同类断言（L96 区 mid_wave / drain 变体 / convergence-write 变体）在断言前给 10s 有界收敛窗；窗满仍残留则由**原断言原文**以完整残留集报错。收敛语义（终将回基线）本就是该断言的意图，修复只是把「瞬时」纠正为「有界等待后」。
- **验证**：修复后单跑 ×2 + `-n 2` ×2 = 4/4 全绿（4 passed 每遍）。

### 3. 会签路由测试竞争（12-15 P4 review P3 披露「4 跑 1 失」）

- 本波 `tests/unit/workflow_runtime/test_countersign_workflow_routes.py` 连续 4 遍 5 passed（`/tmp/p2-20261217/wp4/countersign_{1..4}.log`）+ WP3 改动后回归 37 passed（与 atlas 会签、workflow compare 同批）。按任务口径（连续 4 遍通过）复验通过；如 CI 高负载再现，按 P4 披露口径保留现场再查。

### 4. golden_surface 复验（12-15 已隔离修复）

- 单跑 8 passed ×2 + `-n 2` 8 passed ×2（含 12-15 加的毒编译/幸存两例回归守卫）。隔离夹具在 b828b3f90 上仍有效，复验通过。
