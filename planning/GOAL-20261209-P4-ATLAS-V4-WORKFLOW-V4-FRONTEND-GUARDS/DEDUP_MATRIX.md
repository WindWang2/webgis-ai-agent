# DEDUP_MATRIX — GOAL-20261209-P4 vs 并行波次（2026-12-09 基线）

| 面 | P1（#2404 open） | P2（无 PR） | P3（无 PR） | P5（#2405 open） | 本波 P4 处置 |
|---|---|---|---|---|---|
| `tests/quality/snapshots/openapi.json` | 占（其分支） | — | — | — | 本波因新端点必须刷新；rebase 冲突时以重刷为准（快照是派生物，后到者重刷） |
| `docs/dev/endpoint-scope-matrix.csv` | — | — | — | 占（其分支） | 本波新增端点登记新行；rebase 双方保留各自行 |
| `scripts/refresh_derived_artifacts.py` | 占（仅其分支） | — | — | — | master 无此文件，本波不依赖，手动刷新 |
| `CHANGELOG.md` | 占 | — | — | — | 本波不碰（PR body 附条目草稿） |
| `.goal-loop-ledger.md` | 占 | — | — | — | 本波不碰（只写本目标 LEDGER.md） |
| `frontend/package.json` / `pnpm-lock.yaml` | — | — | — | — | 本波零改动（无新依赖） |
| `quality-e2e.yml` / `SHARD_RED_LIST.md` | — | — | 占 | — | 本波不碰 |
| `frontend/e2e/journeys/` 既有旅程（j1/g48/j30/j7/j68…） | — | — | 占（修复） | — | 本波只新增 j69/j70 |
| `frontend/e2e/helpers/registry.ts` | — | — | — | — | 本波末尾追加 2 行（P3 如有新增行 rebase 时双方保留） |
| `frontend/lib/i18n/messages.ts` | — | — | 占（j30/j7 缺键） | — | 本波只新增命名空间注册行；rebase 双方保留 |
| `frontend/messages/*/chat.json` | — | — | — | 占 | 本波不碰 chat.json（新键全部落在 atlasGrid/workflowEditor/workflowSchedule） |
| `app/services/workflow_runtime/{reuse,fingerprints}.py` | — | 占（语义面） | — | — | 本波只读复用，不改语义 |
| `migrations/env.py` | 占（其分支） | — | — | — | 本波不碰；新迁移只加 revision 文件 |
| Pi 文件 | — | — | — | 占 | 本波不碰 |
| ADR 编号 | — | — | — | 0337 | 本波用 **0336**（当前 master 最大 0335） |

## 冲突预案

1. **openapi.json**：若 rebase 时 P1 已合入并重刷快照，直接在合并结果上再跑本波刷新命令（一次重刷覆盖双方端点）。
2. **endpoint-scope-matrix.csv**：纯追加型 CSV，rebase 手工保留两侧行即可。
3. **registry.ts / messages.ts**：同为追加型，双方保留。

## 追记（2026-12-10 review 清偿）

- `app/models/project.py`：本波唯一接触 = `WorkflowScheduleRun` 类 docstring 的
  漂移修正（skipped「词表预留不写」→「ADR-0336 已实装」），零语义/零列变更；
  该文件不被任何并行波占用（P1 动 `app/models/__init__.py`，无冲突面）。
- `frontend/lib/api/project.ts` / `lib/hooks/use-workflow-workspace.ts` /
  `components/sidebar/workflow/{recovery-actions,run-inspector}.tsx` /
  `components/sidebar/project-tab.tsx`：WP5 明示目标面（续跑 UI 入口），
  全部为可选 prop/可选参数扩展（缺省行为逐位不变）；DEDUP 无并行波占用记录。
