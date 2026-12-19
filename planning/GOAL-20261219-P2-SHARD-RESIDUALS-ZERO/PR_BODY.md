# PR: p2(goal-20261219-p2-shard-residuals-zero): 后端分片红灯清单残余归零——Pi 对话链 7 例 + 作业丢失清扫 + 能力误声明棘轮 + 工具说明护栏 + worker 崩溃取证 + 六分片实测

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（2026-12-19，P2 基础完善分片）。前置：12-19 红灯清单（`docs/quality/SHARD_RED_LIST.md` 12-19 版）16 项去重残余，其中 12 项（本波所有权面）归零、P1 归属面如实留红。
- Baseline：`origin/master @ d8cd41025`（2026-12-19，执行时实测无前移；open PR/issue 均为 0）。
- Dedup：当晚并行波 P1（gate-tail-derived-lock-debt，在飞）占派生管线/基线/lock——本波只再生自身漂移的派生文件（#2477 先例），基线文件/lock/工作流/CHANGELOG 零接触；P3/P4/P5/P6/P7 占用面零触碰。

## 根因与证据（Problem Evidence）

1. **Pi 对话链 7 例**（分片 1/4/5/6）：根因收敛于两个 12-18 刻意产品变更（随 #2474 合并列车入 master），**全部测试过期，产品零改动**：
   - D04 `31119bbcd`（空 final answer 不再伪装成成功 task_complete）：流式泵在 `agent_settled` 且无用户可见正文时抑制 task_complete、改发 `task_error(empty_result)`（`app/agent_pi_bridge.py:4652-4662`）。5 个旧测试夹具无正文脚本 → 撞守卫（`assert 0 == 1` / StopIteration / 拒答降级腿不可达——拒答降级只在 completed 态可达，`app/services/harness_kernel/settle.py:845-849`）。
   - D03 `3b6b67b8d`（只读工具不再推进 unchanged_map 硬停连击）：`app/services/chat/no_progress.py:296-306` 对 is_read_only 早退。nested_no_progress 夹具的 `qa_read` 是 pure → 连击恒 0 → 硬停永不触发。
2. **作业丢失清扫**（分片 2）：#2469（`f468d5666`）把 stale 阈值所有权移入 `sweep_stale`（SELECT 与条件 UPDATE 共用 `require_heartbeat_before=cutoff` 心跳复查），chaos 注入层 `_hyper_stale_find`（`tests/fixtures/chaos.py:645`）签名未跟进 → `TypeError`。产品路径本身正确。
3. **能力误声明棘轮**（分片 3）：三个物化工具（materialize_dataset / materialize_remote_raster_asset / read_coverage_subset）声明 `dataset_materialization` 而算法派生面只有 GBIF/Open-Meteo（8f60eeeae 批量声明晚于棘轮基线）→ suspected_misdeclaration 17→20。
4. **工具说明护栏**（分片 5，单文件绿/分片红）：spawn_subagent 说明在注册期拼接全局 `SUBAGENT_ROLES` 快照（`app/tools/subagent.py` `_role_budget_lines`）；`agent_swarm` import 期注入 4 专家角色 → 632→762 > 640。生产启动必 import agent_swarm = 真实生产形态超限，且长度随 import 顺序漂移（分片/单文件不一致的根源）。
5. **worker 崩溃**（WP6）：12-17/12-19 两度转储均为 GC pass 内段错误、落点漂移；已排除假设清单沿用 12-18 波 D10。本波诊断遍（PYTHONMALLOC=debug + faulthandler）结论见下。

## 改动清单（Architecture & Files）

- **WP2（只动测试，断言零改动）**：5 个 Pi 测试文件的夹具/脚本补最小 `text_delta` 正文（D04 契约下 turn 有用户可见正文才走成功终态）；nested_no_progress 夹具增设 `qa_mutate`(state_mutation) 供顶层停滞路径（D03 后只读豁免），嵌套保持 pure 只读。
- **WP3**：chaos `_hyper_stale_find` 补 `cutoff` 形参同口径转发；worker-loss 用例播种真实陈旧心跳（`heartbeat_age_s=2×DEFAULT_STALE_AFTER_S`）；新增 `test_sweep_loses_race_to_concurrent_heartbeat`（find_stale seam 确定性重排：SELECT 命中 → 心跳刷新 → 条件 UPDATE 必须匹配 0 行）。
- **WP4**：`public.observation.materialize.tool_candidates` += 三物化工具（补算法链；目录 bullet 不投影 tool_candidates、算法计数 276 不变 → ALGORITHM_CATALOG.md 字节不变）。**不修 output_semantic_type**（谎报输出面，有真实路由消费方）。
- **WP5**：角色预算表移出 spawn_subagent 说明（删除 `_role_budget_lines`）；按需发现 = role 参数说明 + 未知 role fail-closed 报错列出全部可用角色；两个契约测试同步改钉（护栏 ≤640 + 报错清单 + 专家只读在角色对象上）。
- **派生链再生**（本波自身漂移，#2477 先例）：QUALITY_MANIFEST.md、quality-manifest.json、certifications ×4、BENCHMARK_MANIFEST.md、execution-catalog ×3、generated-artifacts.json（账本 --update）。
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

## 六分片结果表（WP7 实测，当前头部）

<!-- SHARD_RESULTS_PLACEHOLDER -->

## worker 崩溃结论（WP6）

<!-- WORKER_CRASH_PLACEHOLDER -->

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
- `ruff check app/ tests/ main.py manage.py` → All checks passed!
- 邻近面回归：catalog projection + G02 计数 276 → 23 passed；pi_abi_adversarial + findings ratchet → 27 passed；subagent_team_v4 → 28 passed（文件内）；specialist_data_compute → 23 passed
- Debt Ratchet / 结构性能门：<!-- RATCHET_PLACEHOLDER -->
- 关键 Oracle 验证连续两遍一致：<!-- TWICE_PLACEHOLDER -->

## Review 意见与清偿（Independent Review）

<!-- REVIEW_PLACEHOLDER -->

## 风险与回滚（Compatibility & Rollback）

- 兼容性：产品面仅 2 处——① spawn_subagent 说明文本变化（模型可见说明缩短，行为面不变：预算仍由服务端注册表强制执行、按需发现面等价替换说明内嵌表）；② 算法描述符 tool_candidates 扩展（additive：派生 provider 面扩大，无删除）。测试面为夹具同步 + 1 个新增竞态用例。派生文件为本波漂移的确定性再生。
- 回滚：revert 单 commit 即可；无 schema/DB/flag 变更。
- 跨波：P1 在飞（gate-tail-derived-lock-debt）占派生管线与基线——rebase 时账本/manifest 可能需按其产物再收敛；debt_ratchet 留红归属 P1 不变。

## 纪律与证据文件

- 构建节流：中间过程全部单文件定向；分片全量仅收尾（分片 1×2 + 分片 2–6 各 1）；不构建前端；`-n 2`；并行度 ≤2。
- planning：`planning/GOAL-20261219-P2-SHARD-RESIDUALS-ZERO/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 分片日志/junitxml：`/tmp/p2-20261219/final-shards/`；worker 崩溃诊断遍：`/tmp/p2-20261219/diag-shard1/`
