# BASELINE — GOAL-20261130-05-BATCH-GIS-PRODUCTION

- 任务书快照参考 `master=316d8d1590c016150d586059d2f2f9ca004d6266`；运行时重新 fetch 对账。
- Pi 参考 pin `fb0fe823539f6d04850f6e34748c01f01f212e1f` (v0.0.2-8750-gfb0fe8235)。

## 采集命令与日期（2026-12-01 UTC，本机）

| 命令 | 结果 |
|---|---|
| `git fetch origin --prune` | exit 0 |
| `git rev-parse origin/master` | `316d8d1590c016150d586059d2f2f9ca004d6266`（与任务书参考快照一致） |
| `git log -25 --oneline origin/master` | 头部为 #2310 dependabot pypdf 合并；#2304/#2303/#2302/#2301/#2300 已合入 |
| `git ls-tree origin/master vendor/pi` | `160000 commit fb0fe823539f6d04850f6e34748c01f01f212e1f` |
| `gh repo view` | default branch `master`, PUBLIC |
| `gh pr list --state open` | 仅 #2311（02 线 generated-files-lifecycle → master，未合并） |
| `gh pr list --state merged --limit 40` | 最近功能合并：#2304 raster-cube（e8a7c58c）、#2303 query-views（3e39658b）、#2302 carto-acceptance（bab903d2）、#2301 pi-evidence（dff0cc11）、#2300 temporal-network（bdf0a9c0）、#2299 docs（5c3d95a4）、#2298 pi-v170、#2297 view-history、#2296 exact-partition（cf5914b0）、#2295、#2294 publication、#2293 project-exchange、#2292 moving-object、#2291 survey-sampling、#2290 pi-adaptive、#2289、#2288、#2287、#2286 task-data-supply、#2285、#2284、#2283、#2282、#2281、#2280、#2279、#2278 carto-design-series、#2277 gis-model-workflow-authoring（ba9d6ac3）、#2276、#2275 scenario-harness、#2274、#2273、#2272 science-method-lab |
| `gh issue list --state open` | 0 条 |
| 分支/工作树 | 见下方 |

## 本批次五线状态（2026-12-01）

| 线 | 分支 | 状态 vs origin/master | 关键文件面 | PR |
|---|---|---|---|---|
| 01 | `zcode/goal-pi-capability-epoch-20261130-20261130T154817Z` | 0 behind / 21 ahead, 105 files | model_authoring/service.py、workflow_runtime/registry.py、sidebar/ops | 未开 |
| 02 | `zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z` | 0 / 26, 48 files | routes/generated_files.py、routes/map.py、chat/generated-files-panel | **#2311 open** |
| 03 | `zcode/goal-gis-attribute-workbench-20261130-20261130T181419Z` | 0 / 6, 27 files | frontend/components/table/attribute-* | 未开 |
| 04 | `zcode/goal-carto-direct-authoring-20261130-20261130T154958Z` | 0 / 9, 39 files | routes/print_layout.py、workbench/print-layout-* | 未开 |
| 05(本线) | `zcode/goal-parameterized-batch-analysis-20261130-20261130T184953Z` | 自 `316d8d1590` 新建 | — | 未开 |

## 本线 worktree

- BASE = `316d8d1590c016150d586059d2f2f9ca004d6266`
- BRANCH = `zcode/goal-parameterized-batch-analysis-20261130-20261130T184953Z`
- WORKTREE = `/home/kevin/projects/webgis/webgis-parameterized-batch-20261130T184953Z`
- `git submodule update --init vendor/pi` → `fb0fe823539f6d04850f6e34748c01f01f212e1f`（与 pin 一致）
- 初始 `git status --short` 干净。

## 已验证起点的关键合并事实

- #2277 可视化模型/参数化 workflow（`app/services/model_authoring/*`、`frontend/components/model-builder/`）已合并。
- #2296 精确分区/增量复用已合并（cf5914b0）。
- #2275 scenario_harness、#2286 task-data-supply、#2293 工程包、#2278 地图系列、#2303 query views、#2304 cube window、#2300 temporal network 均已合并，可消费。
- #2301 continuation、#2297 history 已合并，不复写其语义。
