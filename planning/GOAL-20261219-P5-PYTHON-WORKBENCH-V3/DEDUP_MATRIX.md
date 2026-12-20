# DEDUP_MATRIX — 本波文件占用 vs 并行波次

| 面 | P1 | P2 | P3 | P4 | P5(本波) | P6 | P7 | 冲突 |
|---|---|---|---|---|---|---|---|---|
| `app/api/routes/python_exec.py` | — | — | — | — | 独占 | — | — | 无 |
| `app/schemas/python_exec_schema.py` | — | — | — | — | 独占 | — | — | 无 |
| `app/services/python_exec/**`（除 `_sandbox_entry.py` 只约束不改动） | — | — | — | — | 独占 | — | — | 无 |
| `app/models/python_exec_run.py` | — | — | — | — | 独占 | — | — | 无 |
| `migrations/**`（0124 已领号） | 占 `refresh_derived_artifacts` 派生面 | — | — | — | 0124 唯一所有 | — | — | 无（漂移项归属 P1，PR body 记录） |
| `app/services/jobs/store.py` | — | 占残余用例 | — | — | **只读消费**，锁不放该文件 | — | — | 无 |
| `frontend/components/python-workbench/**` | — | — | — | — | 独占 | — | — | 无 |
| `frontend/lib/api/python-exec.ts` | — | — | — | — | 独占 | — | — | 无 |
| `frontend/messages/*/pythonWorkbench.json` | — | — | — | — | 仅新增键 | — | — | 无 |
| `frontend/e2e/journeys/j91-*.ts` | — | — | — | — | 独占 | — | — | 无 |
| `frontend/e2e/helpers/registry.ts` | — | — | P3 占注册表顺序 | — | 仅末尾追加 1 行 | — | — | 无（只追加不重排） |
| `frontend/package.json` / `pnpm-lock.yaml` | — | — | — | — | **禁止改动**（不新增前端依赖） | — | — | 无 |
| 出版链文件（地图出版路由/服务） | — | — | — | — | **只读消费**，新端点放 `python_exec.py` 转发 | — | — | 无 |
| Redis 基础设施文件 | — | 占 `app/services/jobs/store.py` | — | — | 新模块放 `app/services/python_exec/run_lock.py` | — | — | 无 |

结论：本波全部写入面均落在所有权清单内；出版链与 jobs/store 只读；派生文件漂移若出现，归属 P1 并在 PR body 记录，不在本波修。
