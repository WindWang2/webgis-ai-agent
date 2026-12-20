# BASELINE — 2026-12-19 P2 分片残余归零

- worktree：`/home/kevin/projects/webgis/wt-20261219-p2`，分支 `zcode/p2-shard-residuals-zero-20261219-d8cd4102`
- 基线：`origin/master d8cd41025`（2026-12-19，与任务书基线一致；开局复核 master 无前移）
- open PR / open issue：0（开局检查）
- 输入：`docs/quality/SHARD_RED_LIST.md` 12-19 版（16 项去重残余）

## 一、红灯清单对账表（WP1，2026-12-19 定向单文件复核）

方法：16 项按文件去重为 12 个文件，逐文件在当前头部定向运行
（`.venv/bin/python -m pytest <file> -q --no-cov -p no:cacheprovider --timeout=300 -rfE`）。

| # | 12-19 清单项 | 文件（定向） | 当前读数 | 当前状态 | 归属 |
|---|---|---|---|---|---|
| 1 | `test_pi_sse_idempotency` ×2 | `tests/unit/test_pi_sse_idempotency.py` | 2 failed / 3 passed（`test_duplicate_agent_settled_single_terminal`、`test_map_turn_still_finalizes`） | **仍红** | 本目标 WP2 |
| 2 | `test_pi_stream_nonstream_parity::test_host_closing_step_result_precedes_task_complete_with_ascending_ids` | `tests/unit/test_pi_stream_nonstream_parity.py` | 1 failed / 7 passed | **仍红** | 本目标 WP2 |
| 3 | `test_pi_turn_state_machine::test_stream_turn_records_tool_wait_phase` | `tests/unit/test_pi_turn_state_machine.py` | 1 failed / 18 passed | **仍红** | 本目标 WP2 |
| 4 | `test_pi_bridge_nested_no_progress` ×2 | `tests/unit/test_pi_bridge_nested_no_progress.py` | 2 failed / 1 passed（`test_control_top_level_stall_still_hard_stops`、`test_nested_composition_calls_do_not_advance_the_stall_streak`） | **仍红** | 本目标 WP2 |
| 5 | `test_review_settle_timeout_bridge[True]` | `tests/unit/test_review_settle_timeout_bridge.py` | 1 failed / 1 passed | **仍红** | 本目标 WP2 |
| 6 | `test_chaos_v3::test_worker_loss_sweeps_and_allows_retry` | `tests/quality/test_chaos_v3.py` | 1 failed / 6 passed | **仍红** | 本目标 WP3 |
| 7 | `test_capability_binding_governance::TestLiveRegistryCanary::test_misdeclaration_ratchet_not_growing` | `tests/unit/gis/test_capability_binding_governance.py` | 1 failed / 20 passed | **仍红** | 本目标 WP4 |
| 8 | `test_tool_description_guardrail` ×2 | `tests/quality/test_tool_description_guardrail.py`（注意：实际路径在 tests/quality/，任务书误写 tests/unit/） | 单文件 2 passed | **单文件绿**（分片红待 -n 2 复现，WP5） | 本目标 WP5 |
| 9 | `test_debt_ratchet::test_checked_in_baseline_passes` | `tests/unit/test_debt_ratchet.py` | 1 failed / 62 passed | **仍红** | P1 基线文件（本目标不改基线，如实留红归属） |
| 10 | `test_foundation_v2_infra` ×2 | `tests/unit/gis/test_foundation_v2_infra.py` | 1 failed / 59 passed（残余 `test_benchmark_manifest_matches_registry_projection`） | **部分清偿**：原 2 例红，现 1 例红（1 例已由 #2473–#2477 跨波修复） | P1 派生物（残余 1 项如实归属留红） |
| 11 | `test_cancellation_resource_certification` | `tests/quality/test_cancellation_resource_certification.py` | passed（与 #12 合跑 21 passed / 0 failed） | **已绿**（#2473–#2477 跨波清偿） | 已清偿 |
| 12 | `test_determinism_certification` | `tests/quality/test_determinism_certification.py` | 同上 | **已绿**（#2473–#2477 跨波清偿） | 已清偿 |

**对账结论**：16 项 → 仍红 12（WP2×7、WP3×1、WP4×1、WP5 分片红 ×2、P1 债务棘轮 ×1）+ 部分清偿 1（foundation_v2_infra 残余 1 例）+ 已清偿 2。较 12-19 版净变化：`test_cancellation_resource_certification`、`test_determinism_certification`、`test_foundation_v2_infra` 之一共 3 例由当晚合并的 #2473–#2477 清偿。

## 二、P1 派生物残余的处置口径

`test_debt_ratchet`（P1 基线文件）按任务书边界**不修**：基线文件归 P1，本目标不改。`test_foundation_v2_infra::test_benchmark_manifest_matches_registry_projection` 原归 P1 派生物；WP1 后本波只再生自身代码/测试改动引入的派生漂移（D5，#2477 先例），该例随 BENCHMARK_MANIFEST 再生顺带清偿，reviewer 独立复跑文件 60 passed。红灯清单重写时逐项如实归属；最终另披露 P6 `test_session_fork_merge` 日期炸弹 1 例（非 16 项之一，纯净 `d8cd41025` 同红，P6 禁触面留红）。
