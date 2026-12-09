# BASELINE — GOAL-20261209-P4-ATLAS-V4-WORKFLOW-V4-FRONTEND-GUARDS

- **基线 commit**：origin/master `b89447ec8`（2026-12-09，PR #2403 merge）
- **worktree**：`../wt-20261209-p4`，分支 `zcode/p4-atlas-v4-workflow-v4-frontend-guards-20261209-b89447ec`
- **核对时间**：2026-12-10（开局 `git log origin/master -1` 确认未前移）

## 开局三读结论

### a. 最新 master
`b89447ec8`（first-parent 前 10 条均与本波无重叠：#2403 artifact refresh、#2402 postmerge、#2395–#2401 修复线）。

### b. open PR / issues
- **#2404（P1）**：门禁与依赖清零 + `scripts/refresh_derived_artifacts.py`。**该工具在其分支上，master 无此文件** → 本波手动刷新派生快照（OpenAPI / 字段契约）。其占用 `tests/quality/snapshots/openapi.json`、`requirements.lock`、`CHANGELOG.md`、`.goal-loop-ledger.md`、`migrations/env.py`、`docs/dev/pr-body-template.md` —— 本波全部不碰。
- **#2405（P5）**：Pi 面。占用 `docs/dev/endpoint-scope-matrix.csv`（本波新增端点也要登记该文件 → rebase 时双方保留各自行，记入 DEDUP_MATRIX）、`frontend/messages/*/chat.json`（本波不碰 chat.json）。
- **P2 / P3 无开放 PR** → 其占用面按 prompt 声明处理（分片测试、`SHARD_RED_LIST.md`、`quality-e2e.yml`、既有旅程修复、`messages.ts` 的 j30/j7 缺键由 P3 补）。
- open issues：0。

### c. 关键文档与代码现状（实测）

**图集 v3（ADR-0333，#2380）**：`app/services/atlas_batch/` 12 模块（grid/corridor sheeting、planner、page_compiler、qa、preflight、index_map、manifest、submit、executor、tasks）。QA 8 门在 `qa.py`；预检在 `preflight.py`。无模板、无版本对比、无 QA 报告导出。

**工作流 v3（ADR-0334，#2381）**：`app/services/workflow_runtime/` 36 模块。`schedules.py`（durable job 化 tick + 台账）、`compare.py`（RunCompare）、`templates.py`、`metrics.py`（时间序列）、`webhooks.py`（轮换）、`recovery.py`（resume + from_node API-first）。残余：from_node 无 UI 入口；台账 `skipped` 状态词表预留未实装。

**前端质量现状**：
- a11y lane（`frontend/e2e/a11y/smoke.axe.ts`）硬编码 4 路由（`/`、`/story`、`/geoai`、`/p/[code]`）。**`frontend/app/` 全部 page.tsx 恰为这 4 条**（单 URL 工作台）。`a11y-baseline.json` moderate/minor 桶已全 0（contrast 已 0）。
- i18n 动态键棘轮（`frontend/test/i18n/key-completeness.test.ts`）：DYNAMIC_QUOTA 56 文件 / 99 处拼接点；本波所有权内仅 `components/workflow/editor/RunCompareView.tsx: 1`。另有 QUOTA（不可静态判定）7 文件。
- `frontend/lib/i18n/config.ts` 无路由表（纯 locale 配置）；路由表事实源 = `frontend/app/**/page.tsx`。

**测试基线（--collect-only）**：三目录合计 723 例。测试 DB 均为自有 sqlite factory，无需 PostGIS。
**venv**：主仓 `.venv` editable install；pytest 从 worktree 运行时 rootdir 前插使 `app` 解析到 worktree（已验证）。

## 环境事实

- `pnpm install --frozen-lockfile` 于 worktree frontend 完成（exit 0）。
- OpenAPI 快照路径：`tests/quality/snapshots/openapi.json`（P1 占用，但 master 版由本波刷新——快照刷新是本波新端点的契约义务；rebase 时若 P1 改动冲突以后到者重刷为准，DEDUP_MATRIX 已记）。
