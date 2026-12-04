# BASELINE — P4 WebGIS 可视化工作流编排器

- 原定基线：origin/master `bf00e4a10`（2026-12-03 prompt 下发时）
- **实际基线：origin/master `ca20baee6`（2026-12-04 实测）**。master 已前移：#2344（task→model evolution）、#2343（autonomous geodata supply）、#2314（attribute workbench）、#2346（journey registry fix）、#2345（CI baseline fix）均已合并。按执行协议「若 origin/master 已前移，先重新核对已核对事实」，全部事实在新基线上复核。
- worktree：`../wt-p4`，分支 `zcode/p4-workflow-orchestrator-20261204-ca20baee`（分支名随基线更新，规划目录名保持 GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR 不变）。

## 新基线复核结果（2026-12-04）

- 前端零编排能力仍成立：`frontend/package.json` 无 reactflow/@xyflow/dagre/elkjs/workflow-builder/pipeline-editor（rg 0 命中）。
- `frontend/lib/workflow/` 现有 4 文件：model-graph.ts(+test)、recovery.ts(+test)；`frontend/components/sidebar/workflow/` 面板组：compare-panel、lineage-list、recovery-actions、run-inspector、runtime-inspector（均只读检视）。
- `app/services/workflow_runtime/` 28 文件（含 estimate.py）仍为运行时权威。
- 空白地确认：`app/services/workflow_compiler/`、`app/api/routes/workflow_compiler.py`、`tests/unit/workflow_compiler/`、`frontend/components/workflow/` 均不存在。
- ADR 编号：docs/adr 最大 0316（0316-spatial-prediction-workbench，P3 已合并）→ 本目标用 **0317**，无冲突。
- OpenAPI 再生成脚本：`scripts/gen_api_docs.py`（刷新 docs/api-docs.md 生成区，tests/test_api_docs_drift.py 逐字比对）+ `scripts/generate_endpoint_scope_matrix.py`。

## 占用面（更新后）

- 唯一 open PR：**#2347**（P1 基线门禁收口）。占 `.github/workflows/*`、`CHANGELOG.md`、docs/adr/{0301,0305,0308,0309,0310,0311}、`docs/gis-harness.md`、docs/catalog/**、planning/GOAL-20261203-P1-BASELINE-GATES/**、scripts/{check_dependency_consistency,xfail_ledger}.py、一批 tests/integration/test_pi_* 与 tests/{test_xfail_ledger,test_dependency_consistency,test_cors_prod_startup_audit,test_medium_memory_leaks}.py、tests/survey_sampling/test_api_routes.py、tests/cartography/test_h02_*。**不占** docs/adr/0317、CONTEXT.md、UBIQUITOUS_LANGUAGE.md、app/**、frontend/** → 本目标与其无文件交集；rebase 时仅需避开上述文件。
- 原 prompt 中 #2344/#2343/#2314 的「开放占用」已失效（已合并），但其改动语义仍有效：
  - `frontend/e2e/helpers/registry.ts` 已含 #2344 与 #2346 的注册行 → 本目标仍只**末尾追加 1 行**。
  - `frontend/lib/workflow/model-graph.ts` 被 #2344 改过 → 仍**只读 import 不修改**。
  - `workflow_runtime/{service,registry}.py`、`replay/*`、`pi_post_dispatch.py`、`model_authoring.py` 属已合并代码 → 仍**只读**。
- 并行波次约束不变：package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts 归 P2；CHANGELOG.md 归 P1（#2347 open）；e2e registry 只追加 1 行。
