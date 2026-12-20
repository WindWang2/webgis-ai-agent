# DEDUP_MATRIX — 占用面核对

| 面 | 本波处理 | 依据 |
|---|---|---|
| Pi vendor pin / 下限 | 不改；仅哨兵观察 | 任务书明确 |
| `index.mjs` / bridge / event mapper / turn 文件 | 零改动 | P2 用例修复面 |
| `app/core/network.py` / `data_fabric/security.py` | 零改动；模型运行时内部另建 provider pinning | P4 出站策略面 |
| 决策辅助 | `pi_decision.py` / `pi_decision_wiring.py` / 对应测试 | 本目标唯一所有 |
| LLM HTTP transport | 只在 provider base pinning 最小接线；不重写 transport | WP2 必需，llm_client 不在禁改清单 |
| 决策日志索引 | `decision_log_index.py` 与既有测试 | 本目标唯一所有 |
| 分叉合并 | `artifact_registry.py` 的计数/诊断拆分 + `session_fork.py` 如需要 | WP4 明确；无其他开放 PR 占用 |
| 预算 CLI | `scripts/pi_tool_description_budget.py` 与 quality 测试 | 本目标唯一所有 |
| P1 派生文件 / lockfile / workflows / CHANGELOG | 零改动；漂移只归因 | 任务书边界 |
