# DEDUP_MATRIX — GOAL-20261207-P3 文件所有权与去重

P1–P5 并行波次（同基线 4a73b6787）文件占用矩阵：本波所有权面 vs 他波面
vs 跨域最小触碰。开局三读 open PR = 0，无并发占用；本表按「改动前读数 +
波次落点」静态划分。

## 本波独占所有权面（全部改动落此）

| 域 | 文件 | WP |
|---|---|---|
| 后端分幅 | `app/services/atlas_batch/grid_sheeting.py` | 1 |
| 后端走廊 | `app/services/atlas_batch/corridor_sheeting.py` | 2 |
| 后端覆写 | `app/lib/cartography/publication_ir.py`、`app/lib/cartography/atlas_job_spec.py`、`app/services/atlas_batch/planner.py` | 3 |
| 后端预检 | `app/services/atlas_batch/preflight.py`（新建） | 4 |
| 后端 QA/执行 | `app/services/atlas_batch/qa.py`、`executor.py` | 3/4 |
| 后端编译/索引 | `app/services/atlas_batch/page_compiler.py`、`index_map.py` | 2/3/5 |
| REST | `app/api/routes/atlas_jobs.py` | 1/3/4 |
| 前端 atlas | `components/atlas/*`（polygon-draft / preflight-panel / grid-sheeting-form / grid-sheets-result + 测试） | 1/3/4 |
| 前端 api/store | `lib/api/atlas-jobs.ts`、`lib/store/slices/toolSlice.ts` | 1/3/4 |
| i18n | `messages/{zh-CN,en-US}/{atlasGrid,agent}.json` | 1/3/4 |
| 旅程 | `e2e/journeys/j66-*`、`j67-*`（新建）、`j1-*`、`g48-*`、`j7-*`、`helpers/registry.ts` | 6/9 |
| CI | `.github/workflows/quality-e2e.yml` | 7 |
| j30 | `components/sidebar/data-sources/task-supply-panel*`（任务书面；WP7 缺键修复单唯一所有者） | 7 |
| 后端测试 | `tests/{unit,cartography}/atlas_batch/*`（atlas_batch 域测试） | 1-5 |
| 契约 | `tests/quality/snapshots/api_contract_fields.json`（加性再生，任务书明示流程） | 4 |
| 文档 | `docs/adr/0333-*`（新建）、`docs/user-guide/atlas-grid-sheeting.md`、`UBIQUITOUS_LANGUAGE.md` | 10 |
| 规划 | `planning/GOAL-20261207-P3-*/**` | 全程 |

## 他波所有权面（本波零改动——边界红线）

| 域 | 面 | 归属 |
|---|---|---|
| 依赖 | `frontend/package.json`、`pnpm-lock.yaml` | 禁改（任务书） |
| 工作流前端 | `components/workflow/**`、`messages/*/workflow*.json`、`app/services/workflow_runtime/**` | P4（D12 仅在其测试面登记计数） |
| 质量分片 | `tests/quality/**`（除快照再生）、P2 shard 测试文件 | P2 |
| 生产 CI | `.github/workflows/production.yml` | 禁改 |
| Pi | Pi 桥/清单文件 | P5 |
| chat 核心 | `app/services/chat/**` | 禁改（WP7 仅 messages.ts + components/chat 授权面，本波 j30/j7 修复未落 components/chat） |
| eslint/playwright 配置 | `eslint.config.mjs`、`playwright.config.ts` | 禁改 |

## 跨域最小触碰（改动 + 归因记录）

| 文件 | 触碰 | 归属/理由 | 决策 |
|---|---|---|---|
| `components/map/comparison/comparison-view.{candidate,pane}.test.tsx` | 删 3 个未用类型导入 | P1 遗留、master lint 即红；不修本波 lint 硬门不可能 | D11 |
| `test/i18n/key-completeness.test.ts` | DYNAMIC_QUOTA +1 行登记 | P4 落库的拼接点，棘轮要求留痕 | D12 |
| `components/sidebar/ops/breaker-panel.test.tsx` | 快照 -u 重生成 | #2372 依赖升级序列化漂移，master 即红 | D13 |
| `frontend/AGENTS.md` | next dev 自动块随树提交 | 工具自动写入，文件头自述随树提交 | D14 |
| `tests/cartography/atlas_batch/conftest.py` | fixtures 转出口 +3 行 | 本波测试域 conftest（atlas_batch 域本身归本波） | D15 |
| `components/map/map-panel.tsx`、`lib/raster-authoring/map-click.ts`（只读复用） | map-panel 早退清单 +1 项 | 地图壳层共享面——早退清单是既有扩展点（旧工具同款追加，零逻辑改动） | — |
| `components/agent/agent-run-panel.tsx` | 工具目录 exhaustive Record +1 项 | 新 MapToolId 的既有连带面（TS 穷尽性强制） | — |

## 与既有修复单的关系

- v2 BASELINE 修复单（j30/j7/j61/j1/g48）由本波 WP6/7 承接；j30 采根治
  方案否决掩盖方案（D10）；j7 两态断言（D9）；j61 YAML 隔离按建议落地。
- 静态取证纠正 v2 修复单两处误记（失败 HEAD、`--project=journeys`
  有效性）——见 BASELINE.md「取证纠错」。
