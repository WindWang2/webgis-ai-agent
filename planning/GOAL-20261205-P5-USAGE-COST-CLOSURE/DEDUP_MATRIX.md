# DEDUP_MATRIX — GOAL-20261205-P5-USAGE-COST-CLOSURE

基线 `fdb208fb4`；open PR 开局实读：#2360（p3）、#2361（p2）。

| 面 | 归属 | 本目标动作 | 冲突检查 |
|---|---|---|---|
| `app/services/chat/model_runtime/usage_ledger.py` | **本目标唯一所有** | 带外入账族 + session_usage_summary 合流 | P4 只占 provider.py/strict_compat.py —— 零交集 |
| `app/services/chat/pi_usage_ledger.py` | **本目标唯一所有** | 成本累计 + snapshot 加性键 | 无他波占用 |
| `app/services/chat/pi_event_mapper.py` | **本目标唯一所有** | cost_from_provider 加性提取（1 处） | 无他波占用 |
| `app/services/chat/pi_decision_assist_transport.py` | **本目标唯一所有** | ContextVar 归属 + 入账挂点 | 无他波占用 |
| `app/services/chat/pi_decision_wiring.py` | 无当前波占用（前序 goal 已合并） | +5 行（bind scope） | #2360/#2361 不触 |
| `app/services/chat/plan_orchestrator.py` | 无当前波占用 | make_plan +12 行入账 | #2360/#2361 不触 |
| `app/services/chat/execution_engine.py` | 无当前波占用 | _generate_title +14 行入账 | #2360/#2361 不触 |
| `app/services/chat/pi_rpc_client.py` | 无当前波占用 | WP3 分类器 + 环时间戳 + typed 投影块 | P4 不占（doctor/sentinel 才是 P4 面） |
| `app/api/routes/session_model_views.py` | 本目标唯一所有（P1 占 app/api/** 其余） | continuation.usage_summary 加性键 | P1 面 = migrations/CHANGELOG/其它 api —— 零触碰 |
| `app/schemas/session_context_views_schema.py` | 本目标唯一所有 | **本波零改动**（合流走 extra="allow" 键，schema 无需变） | — |
| `app/tools/**`（含 spatial_reasoning.py） | **P4** | 零触碰（调用点 #6 缓记，DECISIONS D4） | ✅ 不越界 |
| `model_runtime/provider.py`、`strict_compat.py`、`strict-tool-manifest.json`、`scripts/pi_doctor.py`、矩阵 C20 行 | **P4** | 零触碰 | ✅ |
| `migrations/**`、`CHANGELOG.md`、`app/api/**`（session_model_views.py 除外） | **P1** | 零触碰（D1 正是为避开迁移） | ✅ |
| `frontend/**`、`.github/workflows/**`、`atlas_jobs.py` | **P2/P3** | 零触碰 | ✅ |
| ADR 编号 | 0326 已占（merged）；0327=p3（#2360）；0328=p4（#2359） | 本目标取 **0329** | 开局实测 docs/adr 最大 0326 ✅ |
| tests | 本目标只增 `tests/unit/chat/test_usage_cost_closure.py`；既有 test_pi_usage_ledger.py / test_pi_decision*.py / api_contract 零修改 | ✅ |

## 与 P4 的合并顺序说明

P4（#2359）已合入基线 `fdb208fb4`，本分支从其后分叉，无未合并 P4 面。若本 PR 与 #2360/#2361 并行合并：本分支不改前端/atlas/migrations，三方零文件交集，任意顺序合并均无需重排；如 origin/master 前移则按执行协议 rebase 后复跑 api_contract 与字段快照闸。
