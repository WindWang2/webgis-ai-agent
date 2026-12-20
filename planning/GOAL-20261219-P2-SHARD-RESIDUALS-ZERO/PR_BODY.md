# p2: 后端分片红灯清单残余归零（Pi 对话链 7 例 + 作业丢失清扫 + 能力误声明棘轮 + 工具说明护栏 + worker 崩溃根因）+ 六分片实测

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（2026-12-19，P2 基础完善分片）。前置：12-19 红灯清单（`docs/quality/SHARD_RED_LIST.md` 12-19 版）16 项去重残余，其中 12 项（本波所有权面）归零、P1 归属面如实留红；最终实测新披露 P6 日期炸弹 1 例，同样按禁触边界留红归属。
- Baseline：`origin/master @ d8cd41025`（2026-12-19，执行时实测无前移；open PR/issue 均为 0）。
- Dedup：当晚并行波 P1（gate-tail-derived-lock-debt，在飞）占派生管线/基线/lock——本波只再生自身漂移的派生文件（#2477 先例），基线文件/lock/工作流/CHANGELOG 零接触；P3/P4/P5/P6/P7 占用面零触碰。

## 根因与证据（Problem Evidence）

1. **Pi 对话链 7 例**（分片 1/4/5/6）：根因收敛于两个 12-18 刻意产品变更（随 #2474 合并列车入 master），**全部测试过期，产品零改动**：
   - D04 `31119bbcd`（空 final answer 不再伪装成成功 task_complete）：流式泵在 `agent_settled` 且无用户可见正文时抑制 task_complete、改发 `task_error(empty_result)`（`app/agent_pi_bridge.py:4652-4662`）。5 个旧测试夹具无正文脚本 → 撞守卫（`assert 0 == 1` / StopIteration / 拒答降级腿不可达——拒答降级只在 completed 态可达，`app/services/harness_kernel/settle.py:845-849`）。
   - D03 `3b6b67b8d`（只读工具不再推进 unchanged_map 硬停连击）：`app/services/chat/no_progress.py:296-306` 对 is_read_only 早退。nested_no_progress 夹具的 `qa_read` 是 pure → 连击恒 0 → 硬停永不触发。
2. **作业丢失清扫**（分片 2）：#2469（`f468d5666`）把 stale 阈值所有权移入 `sweep_stale`（SELECT 与条件 UPDATE 共用 `require_heartbeat_before=cutoff` 心跳复查），chaos 注入层 `_hyper_stale_find`（`tests/fixtures/chaos.py:645`）签名未跟进 → `TypeError`。产品路径本身正确。
3. **能力误声明棘轮**（分片 3）：三个物化工具（materialize_dataset / materialize_remote_raster_asset / read_coverage_subset）声明 `dataset_materialization` 而算法派生面只有 GBIF/Open-Meteo（8f60eeeae 批量声明晚于棘轮基线）→ suspected_misdeclaration 17→20。
4. **工具说明护栏**（分片 5，单文件绿/分片红）：spawn_subagent 说明在注册期拼接全局 `SUBAGENT_ROLES` 快照（`app/tools/subagent.py` `_role_budget_lines`）；`agent_swarm` import 期注入 4 专家角色 → 632→762 > 640。生产启动必 import agent_swarm = 真实生产形态超限，且长度随 import 顺序漂移（分片/单文件不一致的根源）。
5. **worker 崩溃**（WP6）：历史转储的「Garbage-collecting」是中断现场而非根因。本波用普通配置 / `PYTHONMALLOC=debug` / 最小 xdist 三路复现，最终由 `LD_DEBUG=libs,reloc` 定论为 **PyTorch CUDA 13 wheel × 本机 glibc 动态链接器断言**（`libtorch_cpu.so` relocation，进程 exit 127）；独立 `import torch` 同红，换回上一波验证过的 `torch==2.16.0+cu132` 构建后原失败用例与毒源簇全绿。环境侧根因，仓库代码/lock 零改动。
6. **P6 日期炸弹（六分片新披露，非 16 项之一）**：`test_session_fork_merge::test_merge_decisions_appended_by_ts_with_source_annotation` 断言 `original_ts.startswith("2026-12-1")`；fork 诞生条目用真实时钟，12-20 起必然失败。当前头单文件与纯净 `d8cd41025` 同红；测试文件与 `session_fork.py` 本波零改动，按 P6 禁触边界留红归属。

## 改动清单（Architecture & Files）

- **WP2（只动测试，断言零改动）**：5 个 Pi 测试文件的夹具/脚本补最小 `text_delta` 正文（D04 契约下 turn 有用户可见正文才走成功终态）；nested_no_progress 夹具增设 `qa_mutate`(state_mutation) 供顶层停滞路径（D03 后只读豁免），嵌套保持 pure 只读。
- **WP3**：chaos `_hyper_stale_find` 补 `cutoff` 形参同口径转发；worker-loss 用例播种真实陈旧心跳（`heartbeat_age_s=2×DEFAULT_STALE_AFTER_S`）；新增 `test_sweep_loses_race_to_concurrent_heartbeat`（find_stale seam 确定性重排：SELECT 命中 → 心跳刷新 → 条件 UPDATE 必须匹配 0 行）。
- **WP4**：`public.observation.materialize.tool_candidates` += 三物化工具（补算法链；目录 bullet 不投影 tool_candidates、算法计数 276 不变 → ALGORITHM_CATALOG.md 字节不变）。**不修 output_semantic_type**（谎报输出面，有真实路由消费方）。
- **WP5**：角色预算表移出 spawn_subagent 说明（删除 `_role_budget_lines`）；按需发现 = role 参数说明 + 未知 role fail-closed 报错列出全部可用角色；两个契约测试同步改钉（护栏 ≤640 + 报错清单 + 专家只读在角色对象上）。
- **派生链再生**（本波自身漂移，#2477 先例）：QUALITY_MANIFEST.md、quality-manifest.json、certifications ×4（账本 input_fingerprint）、BENCHMARK_MANIFEST.md、execution-catalog ×3、generated-artifacts.json（账本 --update）。
- **红灯清单重写**：`docs/quality/SHARD_RED_LIST.md` 当前头部实测版。
- 新增：无新文件（竞态用例入既有 `tests/quality/test_chaos_v3.py`）；不新增 ADR。

## 红灯清单对账表（WP1 实测，16 项）

| 项 | 12-19 版归属 | 当前头部定向复核 | 终态 |
|---|---|---|---|
| test_pi_sse_idempotency ×2 | P6 | 2 failed | **本波清偿**（测试过期） |
| test_pi_stream_nonstream_parity ×1 | P6 | 1 failed | **本波清偿** |
| test_pi_turn_state_machine ×1 | P6 | 1 failed | **本波清偿** |
| test_pi_bridge_nested_no_progress ×2 | P6 | 2 failed | **本波清偿** |
| test_review_settle_timeout_bridge[True] ×1 | P6 | 1 failed | **本波清偿** |
| test_chaos_v3::worker_loss ×1 | P3(#2469) | 1 failed | **本波清偿** |
| test_capability_binding_governance ×1 | P5 | 1 failed | **本波清偿**（20→17） |
| test_tool_description_guardrail ×2 | P6 | 单文件绿/分片红 | **本波清偿**（762→220） |
| test_debt_ratchet ×1 | P1 | 1 failed | 留红归属 P1（基线文件禁触，P1 在飞清偿） |
| test_foundation_v2_infra ×2 | P1 | 1 failed（另一例已由 #2473–#2477 清偿） | benchmark parity **本波链再生顺带清偿** |
| test_cancellation_resource_certification ×1 | P1 | passed | 已由 #2473–#2477 清偿 |
| test_determinism_certification ×1 | P1 | passed | 已由 #2473–#2477 清偿 |

## 六分片结果表（WP7 实测，当前头部；`-n 2 --dist loadfile`，单分片 60 分钟帽）

| 分片 | passed | skipped | xfailed | failed | worker 崩溃 | 用时 | 归属 |
|---|---:|---:|---:|---:|---:|---|---|
| 1A | 7694 | 24 | 0 | 0 | 0 | 45:36 | — |
| 1B | 7693 | 25 | 0 | 0 | 0 | 50:56 | —；与 1A 同失败空集 |
| 2 | 6983 | 14 | 5 | 0 | 0 | 40:20 | — |
| 3 | 6086 | 29 | 0 | 1 | 0 | 51:46 | P1：`test_debt_ratchet`（纯净基线同红） |
| 4（最终复跑） | 5891 | 35 | 1 | 0 | 0 | 38:26 | — |
| 5 | 6140 | 47 | 0 | 1 | 0 | 39:09 | P6：`test_session_fork_merge` 日期炸弹（纯净基线同红） |
| 6 | 5860 | 53 | 0 | 0 | 0 | 19:18 | — |
| **合计（7 个读数）** | **46347** | **227** | **6** | **2** | **0** | — | **P1×1 + P6×1；无归属 = 0** |

首轮分片 4 的两个失败均不进入最终读数：`test_quality_report::test_report_current` 由 review 后 manifest→report 下游漏再生导致，已补跑 `gen_quality_report.py` + 账本更新；`test_manage_cli::test_create_admin_unreachable_postgres_fails_without_traceback` 首次观测到子进程 SIGSEGV（非 xdist worker 崩溃），隔离单例与全文件 7 passed、最终分片复跑绿，**无原生转储，不宣称已定位该一次性 `-11`，保留首轮记录、不以重跑声称根治**。

## worker 崩溃结论（WP6）

**根因已定并修复（执行环境侧，非产品回归）**：

- 普通配置与 `PYTHONMALLOC=debug` 均在 shard 1 尾部同一簇复现（`tests/integration/modelops/*` + `test_rag_embedding_offline`）；最小 xdist（5 文件）7 秒确定性复现。faulthandler 直写 0 字节 → 排除 Python 层异常。
- `LD_DEBUG=libs,reloc` 终帧：`relocation processing: .../torch/lib/libtorch_cpu.so` → `Inconsistency detected by ld.so: ... elf_machine_rela_relative: Assertion 'ELFW(R_TYPE) (reloc->r_info) == R_X86_64_RELATIVE' failed!`，进程 exit 127。独立 `.venv/bin/python -c 'import torch'` 同红。
- 本 worktree 按 lock 从 PyPI 装到 `torch==2.16.0`（CUDA 13 wheel），该 wheel 的 `libtorch_cpu.so` 在本机 glibc 上触发动态链接器断言；上一波可用环境为同版本 `2.16.0+cu132`（CUDA 13.2 wheel）。模型后端 lazy probe（`app/lib/modelops/backends.py:122-130`）按设计 import torch，但 glibc assert 直接 abort 进程，Python `except Exception` 无法捕获 → xdist `node down`。
- 修复：仅修正 venv（`uv pip install --reinstall --no-deps torch==2.16.0+cu132 --index-url https://download.pytorch.org/whl/cu132`）；`requirements.lock` 与仓库代码零改动。原失败两例 2 passed；毒源簇 xdist 21 passed / 1 skipped / 0 crash。
- 历史 `PYTEST_GC_FREEZE=1` 不能规避 native loader abort（本波双遍 freeze 仍 9 node down），不再作为本根因的验收缓解；正式分片使用修正环境 + 默认 GC。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/test_pi_sse_idempotency.py -q --no-cov` → 5 passed
- `pytest tests/unit/test_pi_stream_nonstream_parity.py -q --no-cov` → 8 passed
- `pytest tests/unit/test_pi_turn_state_machine.py -q --no-cov` → 19 passed
- `pytest tests/unit/test_pi_bridge_nested_no_progress.py -q --no-cov` → 3 passed
- `pytest tests/unit/test_review_settle_timeout_bridge.py -q --no-cov` → 2 passed
- `pytest tests/quality/test_chaos_v3.py -q --no-cov` → 8 passed（含新增竞态用例）
- `pytest tests/unit/gis/test_capability_binding_governance.py -q --no-cov` → 21 passed；govern_live_registry().counts = {suspected_misdeclaration: **17**, metadata_missing: 63, legal_multi_provider: 190}（改前 20/63/188）
- `pytest tests/quality/test_tool_description_guardrail.py -q --no-cov` → 2 passed；注入态说明 762→**220** chars（护栏 640）
- 分片态复现（先 specialist 后 guardrail 同进程）→ 25 passed
- `pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q --no-cov` → 59 passed
- `uvx ruff check app/ tests/ main.py manage.py` → All checks passed!
- 邻近面回归：catalog projection + G02 计数 276 → 23 passed；pi_abi_adversarial + findings ratchet → 27 passed；subagent_team_v4 → 28 passed（文件内）；specialist_data_compute → 23 passed
- Debt Ratchet / 结构性能门：debt_ratchet 本波分支与纯净 `d8cd41025` 读数**逐字节相同**（dict_str_any 9654、except_silent 358、per-file/god_modules 全同）→ 本波债务零恶化，红项归属 P1；结构性能门 7 passed / 1 skipped（同基线）。
- 最终修改面回归（10 个测试文件，一次收尾）：**121 passed / 0 failed**；`tests/test_manage_cli.py` 全文件 **7 passed**；文档/派生闸 4 文件 **24 passed**。
- 关键 Oracle 验证连续两遍一致：修改面第二遍 119 passed（review P2 前）+ review P2 新增面 54 passed；worker 崩溃修正后毒源簇 xdist 21 passed / 1 skipped / 0 crash。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent（与实现者分离；commit 8bede24b1 全 diff）；结论：**ACCEPT**。
- 计数：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×6。
- 逐条清偿：P2-1 manifest 测试索引缩水 → docstring 补回 `spawn_subagent` 字面量 + manifest 再生（索引回 9 文件）；P2-2 fault legacy 分支失测 → 新增 `test_worker_loss_fault_legacy_find_stale_without_cutoff`；P2-3 capability_tool_map 消费面未钉 → 新增派生面/复用面双面断言。三条已提交（8d67ea5e3），54 passed。
- 未清偿项：无 P0/P1；P3 为披露/口径备注。独立复跑：Pi 37 passed、chaos 8 passed、governance+guardrail 23 passed、team_v4+specialist 51 passed、foundation 60 passed、heartbeat fence 6 passed、artifact graph 6 passed。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：产品面仅 2 处——① spawn_subagent 说明文本变化（模型可见说明缩短，行为面不变：预算仍由服务端注册表强制执行、按需发现面等价替换说明内嵌表）；② 算法描述符 tool_candidates 扩展（additive：派生 provider 面扩大，无删除）。测试面为夹具同步 + 1 个新增竞态用例。派生文件为本波漂移的确定性再生。
- 回滚：revert 本波提交即可；无 schema/DB/flag 变更，无回滚开关。
- 残余风险：PyTorch wheel 构建差异是本机执行环境风险（已用 `2.16.0+cu132` 修正并记录）；其他环境若安装到不可用的 native wheel，仍可能触发同类 loader abort。Debt Ratchet 红项归 P1（本波零恶化）；P6 日期炸弹在 12-20 起稳定红，归 P6 测试所有者清偿。
- 跨波：P1 在飞（gate-tail-derived-lock-debt）占派生管线与基线——rebase 时账本/manifest 可能需按其产物再收敛；debt_ratchet 留红归属 P1 不变。

## Out of Scope

- 不改 P1 的派生管线、`requirements.lock`、debt/结构基线、工作流、`CHANGELOG.md`、`.goal-loop-ledger.md`；本波只再生自身代码/测试改动引入的派生漂移（#2477 先例）。
- 不改 P3 制图/性能/前端单测、P4 出站策略/安全测试/`ci-queue-triage.yml`、P5 `python_exec`/工作台前端、P6 `model_runtime/**`/`pi_decision_*`/`session_fork.py`/`scripts/pi_*`、P7 工作流通知出站文件。
- 不新增 ADR；不调整误声明棘轮（17）与说明护栏（640）上限；不合并 PR、不等线上 CI。
- 不修 P6 `test_session_fork_merge` 的日期炸弹断言：该文件与 `session_fork.py` 属 P6 禁触面；留红归属已写入红灯清单。

## 纪律与证据文件

- 构建节流：中间过程全部单文件定向；分片全量仅收尾（分片 1×2 + 分片 2–6 各 1）；不构建前端；`-n 2`；并行度 ≤2。
- planning：`planning/GOAL-20261219-P2-SHARD-RESIDUALS-ZERO/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 分片日志/junitxml：`/tmp/p2-20261219/final-shards/`；worker 崩溃诊断遍：`/tmp/p2-20261219/diag-shard1/`
