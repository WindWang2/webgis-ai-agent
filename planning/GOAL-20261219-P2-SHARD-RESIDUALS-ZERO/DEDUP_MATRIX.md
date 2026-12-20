# DEDUP MATRIX — 2026-12-19 P2 分片残余归零

12-19 红灯清单 16 项（18 失败去重）与本波工作包的映射；跨波占用面对照。

## 一、16 项 → 工作包映射

| 红灯项 | 本波 WP | 终态（本波） | 归属变化 |
|---|---|---|---|
| test_pi_sse_idempotency ×2 | WP2 | **已清偿**（测试过期：D04 夹具同步） | P6 → 本波 |
| test_pi_stream_nonstream_parity ×1 | WP2 | **已清偿**（同上） | P6 → 本波 |
| test_pi_turn_state_machine ×1 | WP2 | **已清偿**（同上） | P6 → 本波 |
| test_pi_bridge_nested_no_progress ×2 | WP2 | **已清偿**（测试过期：D03 夹具同步） | P6 → 本波 |
| test_review_settle_timeout_bridge[True] ×1 | WP2 | **已清偿**（同上） | P6 → 本波 |
| test_chaos_v3::test_worker_loss_sweeps_and_allows_retry ×1 | WP3 | **已清偿**（夹具 cutoff 口径 + 播种 + 竞态用例） | P3(#2469) → 本波 |
| test_capability_binding_governance::misdeclaration_ratchet ×1 | WP4 | **已清偿**（补算法链 20→17） | P5 → 本波 |
| test_tool_description_guardrail ×2 | WP5 | **已清偿**（预算表移出说明 762→220） | P6 → 本波 |
| test_debt_ratchet ×1 | — | **留红归属 P1**（基线文件禁触；P1 在飞清偿中） | 不变 |
| test_foundation_v2_infra ×2（原 18 失败中的 2 例） | 派生链 | benchmark_manifest 字节 parity **顺带清偿**（链再生）；另一例 #2473–#2477 已清 | P1 → 部分本波 |
| test_cancellation_resource_certification ×1 | — | **已由 #2473–#2477 清偿**（WP1 实证） | P1 → 已清 |
| test_determinism_certification ×1 | — | **已由 #2473–#2477 清偿**（WP1 实证） | P1 → 已清 |

## 二、与本波 diff 的占用面隔离

| 波次 | 占用面 | 本波 diff 是否涉及 |
|---|---|---|
| P1 | 派生管线、requirements.lock、debt/结构基线、工作流、CHANGELOG | 派生文件仅本波自身漂移的再生（#2477 先例；基线/lock/工作流/CHANGELOG 零接触）；debt_ratchet 留红归属 |
| P3 | 制图闭环、性能基准、前端单测、注册表顺序失败用例及其产品面 | 否 |
| P4 | 出站策略文件、安全测试、ci-queue-triage.yml | 否 |
| P5 | python_exec 文件、工作台前端 | 否（test_capability_binding_governance 的修复面是算法链登记，非 P5 数据访问契约文件） |
| P6 | model_runtime/**、pi_decision_*、session_fork.py、scripts/pi_* | 否（WP2 只动 tests/，产品零改动） |
| P7 | 工作流通知出站文件 | 否 |

## 三、本波改动文件清单（预期 diff 面）

- 产品：`app/tools/subagent.py`（WP5）、`app/lib/gis/algorithms/data_access.py`（WP4）
- 测试：`tests/unit/test_pi_sse_idempotency.py`、`tests/unit/test_pi_stream_nonstream_parity.py`、`tests/unit/test_pi_turn_state_machine.py`、`tests/unit/test_pi_bridge_nested_no_progress.py`、`tests/unit/test_review_settle_timeout_bridge.py`、`tests/fixtures/chaos.py`、`tests/quality/test_chaos_v3.py`、`tests/unit/gis/test_capability_binding_governance.py`、`tests/unit/test_subagent_team_v4.py`、`tests/unit/test_specialist_data_compute.py`
- 派生（本波漂移再生）：`docs/quality/QUALITY_MANIFEST.md`、`docs/quality/quality-manifest.json`、`docs/quality/quality-report.json`、`docs/quality/certifications/*.md` ×4（账本 input_fingerprint）、`docs/science/BENCHMARK_MANIFEST.md`、`docs/catalog/execution-catalog/*` ×3、`docs/quality/generated-artifacts.json`
- 文档：`docs/quality/SHARD_RED_LIST.md`（重写）、`planning/GOAL-20261219-P2-SHARD-RESIDUALS-ZERO/*`
