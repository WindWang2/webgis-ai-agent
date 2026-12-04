# DEDUP_MATRIX — P4 与并行 PR/波次占用对照

基线：origin/master `ca20baee6`（2026-12-04）。open PR 仅 #2347（P1）。

| 文件/目录 | 本目标动作 | 其他所有者 | 冲突处置 |
|---|---|---|---|
| `app/services/workflow_compiler/`（新增） | 新建 | 无 | 绿地 |
| `app/api/routes/workflow_compiler.py`（新增） | 新建 | 无 | 绿地；聚合处只加 import/include 行 |
| `app/services/workflow_runtime/*` | **只读**（estimate/service/registry） | #2344/#2343 已合并入 master | 不改，只调用 |
| `app/lib/harness/replay/*`、`app/services/chat/pi_post_dispatch.py` | 只读 | #2344 已合并 | 不改 |
| `app/api/routes/model_authoring.py` | 不改 | #2344 已合并 | 不碰 |
| `tests/unit/workflow_compiler/`（新增） | 新建 | 无 | 绿地 |
| `docs/api-docs.md`、`tests/quality/snapshots/*` | 重生成 | #2343 已合并；#2347 未占 | 提 PR 前 rebase 后再生成一次 |
| `frontend/lib/workflow/types.ts`、`workflow-compiler.ts`（新增） | 新建 | 无 | 绿地 |
| `frontend/lib/workflow/model-graph.ts` | **只读 import** | #2344 已合并 | 不修改 |
| `frontend/components/workflow/editor/`（新增） | 新建 | 无 | 绿地 |
| `frontend/components/sidebar/workflow/` 面板组父容器 | 加「编辑器」标签 | 无现行占用 | 最小改动 |
| 会话/结果卡片组件 | 加「固化为工作流」按钮 | 无现行占用 | 最小改动 |
| `frontend/messages/{zh-CN,en-US}/workflowEditor.json`（新增） | 新建 | 无 | 绿地 |
| `frontend/messages/*/modelBuilder.json`、`taskSupply.json` | 不改 | — | 禁区 |
| `frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts` | 不改 | P2 | 禁区；journey 放既有 smoke project |
| `frontend/components/table/**`、`frontend/lib/attribute-table/**` | 不改 | #2314 已合并 | 禁区 |
| `frontend/e2e/journeys/j56-workflow-editor.journey.ts`（新增） | 新建 | 无 | 绿地 |
| `frontend/e2e/helpers/registry.ts` | **末尾追加 1 行** | #2344/#2346 已合并 | 只追加，rebase 后保双方行 |
| `CHANGELOG.md`、`requirements*`、`pyproject.toml`、`.github/workflows/*` | 不改 | #2347（P1, open） | 禁区 |
| `docs/adr/0317-workflow-orchestrator.md`（新增） | 新建 | 无（0316 已被 P3 用） | 绿地 |
| `CONTEXT.md`、`UBIQUITOUS_LANGUAGE.md` | 更新 Workflow 词条 | #2347 未占 | 允许；rebase 后核对 |
| `docs/gis-harness.md` | 不改 | #2347 占 | 禁区（只读） |
| `planning/GOAL-20261203-P4-WORKFLOW-ORCHESTRATOR/*` | 新建 | 无 | 绿地 |
| `.goal-loop-ledger.md` | **不改**（#2344 历史约定） | — | 用本目录 LEDGER.md |

结论：与唯一 open PR #2347 零文件交集；与已合并 #2344/#2343/#2314 的交集文件全部保持只读或纯追加。
