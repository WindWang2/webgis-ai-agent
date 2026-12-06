# DEDUP_MATRIX — GOAL-20261205-P3

日期：2026-12-05 ｜ 基线：origin/master `fdb208fb4` ｜ open PR：0（实测 `gh pr list --state open` 为空）

| 波次 | 占用面 | 与本目标交集 | 处置 |
|---|---|---|---|
| P1（2026-12-05 基线绿/docs truth） | `app/api/**`（atlas_jobs 除外）、`migrations/**`、`CHANGELOG.md`、`tests/unit/api_contract/**` 派生文件 | 契约快照派生文件（atlas_jobs 字段快照、OpenAPI） | 快照只含本目标加性刷新；rebase 后按执行协议第 7 步再刷一次 |
| P2（2026-12-05 波，补账） | `frontend/**`（atlas 相关除外）、`.github/workflows/**`、`.goal-loop-ledger.md` | 无文件交集；共享 `.goal-loop-ledger.md` 本目标不改 | 本目标专属 LEDGER 在 planning 目录 |
| P4（chat constrained sampling） | `app/services/chat/**`、`app/tools/**`、`app/extensions/**` | 零交集 | — |
| P5（pi v1.80 usage） | 同 P4 面 | 零交集 | — |
| ADR 编号 | 现最高 0326 | 本目标 **0327**（P4→0328、P5→0329） | 若被占用则顺延并在此记录（截至落盘未占用） |
| open PR | 检查时 0 | — | rebase 时复核（执行协议第 7 步 `git fetch origin && git rebase origin/master`） |

## 本目标自占面（防止与其他目标撞车）

`app/api/routes/atlas_jobs.py`、`frontend/components/atlas/**`（新目录）、
`frontend/lib/api/atlas-jobs.ts`（+其测试）、`frontend/messages/*/atlasGrid.json`、
`frontend/lib/i18n/messages.ts`（1 行）、`frontend/e2e/journeys/j63-*.ts`、
`frontend/e2e/helpers/registry.ts`（1 行）、`docs/adr/0327-*.md`、
`docs/user-guide/atlas-grid-sheeting.md`（补小节）、
`tests/unit/atlas_batch/test_atlas_jobs_grid.py`（新增）、
`planning/GOAL-20261205-P3-ATLAS-GRID-WORKBENCH/**`。
