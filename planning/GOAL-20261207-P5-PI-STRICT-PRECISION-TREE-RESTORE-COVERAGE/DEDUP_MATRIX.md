# DEDUP_MATRIX — GOAL-20261207-P5（基线 4a73b6787）

| 占用方 | 文件/面 | 本波关系 | 处置 |
|---|---|---|---|
| P1（#2379 OPEN） | `app/services/chat/model_runtime/usage_ledger.py` 注解（+5 注解、dict[str,Any]→object 52 文件批量、except_silent 补 debug 日志） | 本波 WP4/WP5 也改该文件（行为性改动） | 合并顺序 P1 先行；本波改动集中在 coverage 词 / cutoff 归一 / 注释块，与注解行错位小；rebase 时以 P1 为准保留其注解 |
| P1（#2379 OPEN） | `.github/workflows/production.yml`（nightly 接线指向 `tests/integration/test_continuation_real_provider.py`） | 本波 WP6 只改该测试文件本身（P1 不改测试） | 无冲突；PR body 写明衔接（P1 接线在本波扩展后的测试上生效） |
| P1 | `tests/quality/**`、`CHANGELOG.md` | 本波不触碰 | 边界红线 |
| P2 | `agent_pi_bridge.py`、pi_issue2210/pi_surface_metrics 隔离修复 | 本波不改 bridge（红线）；WP3 审计读它只读 | 无冲突 |
| P3（#2380 OPEN） | `frontend/**`、atlas、`quality-e2e.yml`、i18n | 本波不触碰 | 无冲突 |
| P4 | `app/services/workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**` | 本波不触碰（migrations 禁改是 WP4 窗口方案约束的前提） | 无冲突 |
| 本波新增占用 | `app/extensions/webgis-tools/index.mjs`（WP1 回落闸实现落点——任务书所有权行只列 strict-tool-manifest.json，但 400 闸住在此文件，不改无法实现 WP1；边界清单未禁该文件） | 本波唯一所有者 | DECISIONS 记录论证 |
| 本波新增占用 | `app/extensions/webgis-tools/usage_recorder.mjs`（仅当 WP5 需要注解时；当前判定不改） | — | 如不改则删行 |
| ADR 编号 | 0333=P3（#2380 已用）、0334=P4、0335=本波 | 开局核实 docs/adr/ 最大 0332、#2380 用 0333 | 本波用 0335 |
