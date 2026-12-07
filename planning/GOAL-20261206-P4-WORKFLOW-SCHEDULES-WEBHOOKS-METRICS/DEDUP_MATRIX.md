# DEDUP_MATRIX — P4 与并行波次重叠记录（2026-12-06）

| 面 | 本目标 | P1（PR #2365） | P2 | P3（PR #2366） | P5 | 冲突处置 |
|---|---|---|---|---|---|---|
| `app/api/routes/project.py` | POST run 模板守卫（:401 区段）+ list_runs q/status（:443 区段） | **PR 已触该文件**（gh pr view 2365 files 证实） | — | — | — | 区段不相交（P1 改动在其 PR diff 的其他路由）；rebase 时逐冲突人工判读，PR body 披露 |
| `docs/dev/endpoint-scope-matrix.csv`、OpenAPI/契约快照 | 按标准命令重生成（加性新端点） | P1 本波拥有派生文件基线 | — | — | — | 均为「基线 + 各自新端点」的加性重生成；合并次序在后者的 rebase 中以重生成消解 |
| `app/services/workflow_runtime/reuse.py` / `fingerprints.py` | **只读** | — | 占用（基准修复面） | — | — | 不触，无冲突 |
| `frontend/e2e/helpers/registry.ts` | 末尾追加 j64 一行 | — | — | **PR 已触该文件**（j65 行） | — | 追加位置不同行；rebase 时保两行 |
| `frontend/messages/*/workflowEditor.json` | 扩键（加性） | — | — | — | — | P3-20261204 波次后无 open PR 占用；加性无冲突 |
| `frontend/lib/i18n/messages.ts` | 5 处最小注册（workflowSchedule） | — | — | — | — | 无并行占用（P3 #2366 files 无此文件） |
| `.github/workflows/**`、`tests/quality/**`、`CHANGELOG.md` | 不触 | 占用 | — | — | — | 无冲突 |
| atlas / Pi / 用量面 | 不触 | — | — | atlas | Pi/用量 | 无冲突 |
| ADR 编号 | 0331 | — | — | 0330（PR #2366 标题证实） | — | 无冲突 |

## 共享文件纪律
- `app/main.py`：本目标尾部 include_router×2 + lifespan 周期任务——与 P1/P3/P5 的 main.py 触面（无 open PR 触及）不重叠。
- `app/services/task_queue.py`：include 列表追加 1 模块（追加行）。
- 迁移：唯一 head `0114_workflow_package_project_scope` 之下加 `0115`；其他波次新迁移若并行出现，rebase 时以 `alembic heads` 恰 1 为准合并（惯例：后到者改 down_revision 或加 merge 迁移）。

## 追加（实现后实测）
- `docs/dev/endpoint-scope-matrix.csv` 重生成含 1 行**非本目标**的加性行：`POST,/api/v1/atlas/jobs/preview-grid,gis:write,N,N`——master 既有路由未登记的漂移（生成器全量枚举所致）。保留（生成器是权威），合并次序在后者的 rebase 中以重生成消解；PR body 披露。
- `tests/quality/snapshots/{openapi.json,api_contract_fields.json}` 属「派生快照基线」（P1 拥有）但验收命令明确要求本目标重生成——加性变化，BREAKING=0；与 P1 的重叠以此处披露。
- **P5（PR #2367，本波新开）**：`app/main.py` 加 1 行 include_router（project_usage_routes，非尾部注册区）；ADR 编号取 0332（本目标 0331 无冲突）；Pi/用量面与我零交集。后合并者 rebase 消解。
