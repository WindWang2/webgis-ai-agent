# DEDUP MATRIX — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

| 维度 | 结论 |
|------|------|
| 开放 PR | 0 个（`gh pr list --state open` 实测）——无重叠 PR |
| 已合并工作重叠 | #2440/#2439/#2438 已合入基线 8e78987a1；本目标只做「收尾」（限流红灯修复、派生文件再生成、复核、记账），不重做其交付物 |
| Schemathesis 修复归属 | `tests/unit/api_contract/test_schemathesis.py` 为本目标唯一所有（任务书并行波次表）；P2–P5 占用面零接触 |
| 派生文件归属 | `docs/quality/**`、`docs/integration/RELEASE_READINESS.*`、`tests/quality/snapshots/*`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv` 为本目标唯一所有；刷新来源 = derived-artifacts-refresh 工作流（run 49317149607）或本地 `scripts/refresh_derived_artifacts.py` |
| CHANGELOG / 总账 | 本目标唯一所有；`GOAL-20261213-P1` 补行属补账（该波未写总账，明细目录已在库） |
| WP3-4 失败条目归属 | `tests/unit/test_model_catalog_drift_check.py` 的 REPO NameError 属 #2440 交付物缺陷；P2–P5 占用面未覆盖 → 记为下一波候选（本目标不修） |
| 兄弟波次边界 | P2（findings 棘轮/结构基线/Pi 表面/绑定分类/recipes 指纹）、P3（分片剩余红灯 + 年鉴 local_yearbook/local_cartography 债务）、P4（数据访问/地形/瓦片/FAISS/manage.py/GeoAI 前端）、P5（session_fork/continuation_checkpoint/session_cancellation/agent_pi_bridge/harness settle）——本 PR diff 均不含 |
