# DEDUP_MATRIX — GOAL-20261206-P3 vs 并行波（2026-12-06）

| 面 | 本目标（P3-v2） | P1 | P2 | P4 | P5 | 冲突处置 |
|---|---|---|---|---|---|---|
| `app/api/routes/atlas_jobs.py` | **唯一所有者**（includeIndex/走廊块/索引图端点） | `app/api/**`（atlas_jobs 除外） | — | — | — | 无交集 |
| `app/services/atlas_batch/**` | **唯一所有者** | — | — | — | — | 无交集 |
| `app/lib/cartography/print_layout_schema.py` | atlas 请求块（如有加性） | — | — | — | — | 无交集 |
| `tests/unit/atlas_batch` `tests/cartography/atlas_batch` | **唯一所有者**（新增文件为主） | — | — | — | — | 无交集 |
| `tests/cartography/test_label_authoring_model.py`、`test_memory_*` | **禁改**（P2 后端分片） | — | 所有 | — | — | 边界硬约束 |
| `frontend/components/atlas/**`、`frontend/lib/api/atlas-jobs.ts` | **唯一所有者** | — | `frontend/**`（atlas 除外） | — | — | 无交集 |
| `frontend/messages/*/atlasGrid.json` | **唯一所有者**（只加键） | — | — | — | — | 无交集 |
| `frontend/lib/i18n/messages.ts` | **禁改** | — | — | 所有 | — | 边界硬约束；atlasGrid 已注册故无需改 |
| `frontend/e2e/journeys/j63-*.ts` `j65-*.ts`、`frontend/e2e/helpers/registry.ts`（+1 行） | 本目标 | — | — | j64-* | — | registry 只加 1 行不与 P4 冲突（P4 自加 j64 行，rebase 时线性追加无文本冲突） |
| `.github/workflows/**`、`tests/quality/**` | **禁改**（P1） | 所有 | — | — | — | nightly 工作流修改需求写进 PR body 交 P1 |
| `app/services/workflow_runtime/**`、`frontend/components/workflow/**` | **禁改**（P4） | — | — | 所有 | — | 边界硬约束 |
| Pi 与用量文件 | **禁改**（P5） | — | — | — | 所有 | 边界硬约束 |
| `tests/quality/snapshots/api_contract_fields.json` | 契约快照再生成（`API_CONTRACT_FIELDS_UPDATE=1`） | 派生快照基线刷新 | — | — | — | P1 占「派生快照基线刷新」——本目标只做**加性**再生成（新端点/字段），rebase 后重刷一次消解 |
| ADR 编号 | **0330** | — | — | 0331 | 0332 | 任务书预分配；`ls docs/adr` 实测当前最大 0329 |
| CHANGELOG.md | **禁改**（P1） | 所有 | — | — | — | PR body 附条目草稿 |

open PR 检查：`gh pr list --state open` = 0（2026-12-06 开局实测）。
