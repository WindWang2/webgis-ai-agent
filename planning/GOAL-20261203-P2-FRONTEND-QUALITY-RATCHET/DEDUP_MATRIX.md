# DEDUP_MATRIX — P2 前端质量棘轮 vs 开放 PR / 并行波次

核对时点：2026-12-04（开工时 origin/master = `ca20baee6`）。

## 开放 PR（gh pr list --state open）

**空**。原 prompt 列的 6 个占用 PR（#2345 visibility-pin / #2344 model-graph+registry+j55 / #2343 data-sources / #2314 table+attribute-table）已在基线 `ca20baee6` 之前全部合并。本 PR diff 与它们的已合并内容零重叠（本 PR 不触碰上述任何文件）。

## 并行 prompt 波次占用面（仍按禁改清单遵守）

| 波次 | 占用 | 本 PR 是否触碰 |
|---|---|---|
| P4 workflow editor | `frontend/components/workflow/editor/*`、`frontend/lib/workflow/types.ts`、`frontend/messages/*/workflowEditor.json`、`e2e/helpers/registry.ts` 1 行 | 否（diff 0 命中，验收清单可验） |
| #2345 | `frontend/lib/data-plane/visibility-pin.ts` | 否 |
| #2343 | `frontend/components/sidebar/data-sources/*`、`frontend/messages/*/taskSupply.json` | 否 |
| #2314 | `frontend/components/table/*`、`frontend/lib/attribute-table/*` | 否 |
| 后续候选 | 对比度主题、i18n 守卫扩面、其余 4 条 jsx-a11y 规则 | 本 PR 未做（边界） |

## 本 PR 独占文件（prompt 授予唯一所有权）

`frontend/package.json`、`frontend/pnpm-lock.yaml`、`frontend/eslint.config.mjs`、`frontend/playwright.config.ts` —— 其他波次禁止触碰。

## 邻接文件（非独占但低冲突风险，本 PR 修改）

| 文件 | 为什么安全 |
|---|---|
| `.github/workflows/quality-e2e.yml` | 仅 3 行：playwright 命令追加 `--project=journeys`；语义与合并前逐字节等价 |
| `frontend/e2e/journeys/j55-trace-to-model.journey.ts` | #2344 已合并（无开放占用）；1 行 import 修正（存量破坏） |
| `frontend/lib/session/map-state-restore.ts` | 仅 `export` 一个已有内部函数（isAbortError）；无行为变化 |
| `frontend/lib/types/chat.ts` | 尾部追加两个全可选 DTO 接口；无既有类型改动 |
| `frontend/app/globals.css` / `tailwind-theme.css` | 追加 `--accent-strong` 令牌（两主题）+ prose-code 令牌切换 + 1 行 @theme 映射 |
| a11y 修复触及的组件 | poi-info-panel / template-gallery / query-pane / command-palette / settings-panel / embodied-hud / nav-rail / map-decorations / reader-view —— 均不在任何波次占用清单 |
| **boundary 字面偏离（已声明）** | `components/sidebar/data-sources/task-supply-panel.tsx`（4 行键字符串）+ `test/i18n/key-completeness.test.ts`（配额登记 1 条）：#2343 合并漂移导致基线 test:ci 红（stash 验证），验收门要求两遍绿必须清偿；该文件占用方 #2343 已合并且无并行波次认领，改动与 P4/#2344 的 workflowEditor.json 零文件交集 |
| `frontend/e2e/README.md` | lane 划分文档段（本地运行命令同步 --project=journeys 与 test:a11y） |
| `.github/workflows/quality-e2e.yml`（补充） | 除 3 处 --project=journeys 外，nightly mock job 增 1 个独立 axe step（P2-1 清偿，不并入 smoke/full project lane） |

## 冲突预估

无已知占用冲突。若 P4 波后续落 `e2e/helpers/registry.ts` 或 `messages/**`，与本 PR 无文件交集，git 合并无冲突面。
