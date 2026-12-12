# DEDUP_MATRIX — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

对照 origin/master `55aff956c` 与并行波次（P1 PR #2416 / P2 PR #2417 / P3 PR #2418 / P4 已合并 #2413）的占用面去重。

| 面 | 状态 |
|---|---|
| `index.mjs` | 零改动（diff 不含）✓ |
| `app/services/tool_catalog.py` | 仅 tier2 预算逻辑（`_tier2_schema_budget_bytes` + `_enforce_schema_budget` 预算行/装箱/日志）——与 P1 性能修复面（`registry.py` 序列化管线 + `_strip_annotation_keys` + `select_schemas` 出口两行）行区间不相交（审计划界）；后合并者 rebase 复跑两方测试 |
| `app/agent_pi_bridge.py` | **零改动**（归属通道复用既有 `current_out_of_band_session` 读取器，无绑定点需要碰）——与 P1 债务基线冲突归零 |
| 迁移 0118 / Ruff 配置 / `renderer.test.ts` / Schemathesis / `test_planner_runtime_perf.py` / lock（requirements.lock）/ `CHANGELOG.md` / `.goal-loop-ledger.md` | 零改动 ✓ |
| P1 派生文件基线（quality 链 / RELEASE_READINESS / generated-artifacts / endpoint-scope-matrix / api-docs） | 本波按 refresh 工具命令**确定性再生成**（新端点导致，验收清单明示「漂移按其命令刷新」）；非手改基线；requirements.lock 未触碰（lockfile-freshness 残余红 = master 既有 + P1 修复对象） |
| P2 六分片残余测试（`pi_issue2210` / `pi_surface_metrics`） | 零触碰 ✓ |
| P3 年鉴 / 本地制图 | 零触碰 ✓ |
| P4 atlas / workflow 新功能 | 零触碰（diff 不含 `app/services/workflow_runtime/**`）✓ |
| ADR 编号 | 0342（master 最大 0339；P3 用 0340、P4 用 0341 —— 各自 PR 声明，无撞号） |
| 检查点恢复接缝（ADR-0335/0337 三入口） | 第 4 入口（HTTP fork）为加性扩展；`HOST_FORK_ENTRIES` 单一事实源更新；restore_continuation 只读语义未动 |
| portable session（ADR-0337 WP4） | 决策摘要投影为演进（分页全量 + 游标），bundle format/version 不变，旧包双向兼容 |
| pi-observability（ADR-0339 WP1） | provider_switch 块仅加性键（attributed/unattributed/by_design/ratio）；既有键零漂移 |
| 上游哨兵 | §8/§9 为追加节；pin/floor 不动；与 §7（12-10 口径）不重叠 |
