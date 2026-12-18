# BASELINE — GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS

- 任务书标称基线：`origin/master e0d31b89`（2026-12-18）。
- 启动实测：`git fetch origin --prune` 后 `origin/master = fe917e0448215ec6ab0eb578fcb69e9ecb71db50`（Merge PR #2471）。因此按任务书“启动时以实际头部为准”，本目标以 `fe917e044` 为实际基线，并重新核对事实。
- 分支：`zcode/p4-e2e-smoke-cross-feature-journeys-20261218-e0d31b89`（分支名沿用任务书，内容基于实测头部）。
- 工作树：`/home/kevin/projects/webgis/wt-20261218-p4`。

## 任务书已核对事实（待在当前头部复核）

- 最近一次完整 quality-e2e：run 49809795630（提交 b828b3f9），Journey smoke 1 失败 / 37 通过；失败 `j72-workflow-cost-budget-reimport.journey.ts:77`。
- 后续合入 j84–j86 与工作台 v2、视觉闭环、评估闭环、预算护栏等改动。
- 本机此前无 docker；real 车道只能以门控/跳过证据为口径，除非本次实测有 docker。
- 新旅程编号 j87、j88、j89；`frontend/e2e/helpers/registry.ts` 仅末尾追加 3 行。

## 所有权边界

本目标唯一所有：`frontend/e2e/**`、`.github/workflows/quality-e2e.yml`、`frontend/e2e/helpers/registry.ts`（仅追加 3 行）、`frontend/e2e/README.md`、`docs/quality/README.md` 的旅程车道节。产品代码只做旅程暴露缺陷的最小修复，且避开 P1/P2/P3/P5/P6 占用文件。不新增 ADR。

## 当前头部实测（第一轮）

- `quality-e2e` 最近运行：run 50258183365/50012606619 均为 cancelled；run 49809795630 是最近完整失败 run，与任务书一致。
- 本分支 baseline 冒烟复现：41 passed / 1 failed / 2 skipped（3.2m）；唯一失败 j72，断言缺 `usage_scope: workflow_runs`。
- open PR 与 open issue 实测均为空；#2469 已合入 master，`e0d31b899` 之后还有 hotfix `fe917e044`。
- 本机无 docker；rsvg/poppler/gdal/noto-cjk 均存在。
