# DEDUP_MATRIX — GOAL-20261204-P3

| 面 | 占用者 | 本目标动作 |
|---|---|---|
| #2354（open PR）39 文件 | support-transform | 零触碰（`app/main.py` 例外：只 +2 行 include_router；`tests/quality/snapshots/*` 在 rebase 后重生成，只新增本目标端点） |
| P1（CHANGELOG/README/ADR 重编号 0320–0322） | 并行 prompt | 不改 CHANGELOG/README；本目标 ADR 用 **0324**（0317 编排器 ADR 实测未改号，直接引用路径 `docs/adr/0317-workflow-orchestrator.md`） |
| P2 atlas_batch | 并行 prompt | 零触碰 |
| P4/P5 Pi 文件（pi_post_dispatch 等） | 并行 prompt | 零触碰 |
| `WorkflowEngine.compare_runs`（既有，POST /runs/compare） | #2314 既有 | 不修改；新 `diff_runs` 为 step 级 typed 差异，路由为 workflow 级 GET，共存互补 |
| `app/services/workflow_compiler/**`、`app/api/routes/workflow_compiler.py` | #2351 禁区 | 零触碰（base_revision 走自有新路由，DECISIONS D3） |
| `workflow_runtime/{service,registry,estimate,store}.py` | 禁区（只读消费） | 零触碰（compare/templates 是新文件） |
| j62 journey / e2e helpers/registry.ts | j62 已注册 | journey 内容扩展（允许），registry.ts 零改动 |
