# DEDUP_MATRIX — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

- open PR：#2410（fix/local-cartography-routing，用户本地分支 —— cartography/renderer/前端面，与本波零交集）。open issue：0。
- P1 占用面（本波零触碰）：派生文件、requirements.lock、`atlas_jobs.py`/`session_model_views.py` 鉴权修复（D13 披露）、Mypy/Debt Ratchet 棘轮、CHANGELOG.md、`.goal-loop-ledger.md`、production.yml、test_structural_perf_gates / quality manifest 等 quality 面。
- P3 占用面（本波零触碰）：分片 4 负载型 flaky、12-06 D 类、harness 顺序独立性、frontend/e2e/**、quality-e2e.yml、SHARD_RED_LIST.md。
- P4 占用面（本波零触碰）：atlas / workflow 新功能（ADR-0338）。
- P5 占用面（本波零触碰）：app/services/chat/**、model_runtime/**、pi_* 文件、`index.mjs`（本波对 index.mjs 零改动，D9 仅测试侧）。
- 本波触碰面：tests/**（8 文件 + conftest + tier 测试）、app/tools/{semantic_tools,visual_context_tools,user_decision_tools}.py（tier 注释降级）、app/extensions_platform/worker/client.py（kill 回归修复）、tests/conftest.py（4 键钉扎）。无 ADR 新增（任务书明令）；ADR-0338/0339 空闲不动。
