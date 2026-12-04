# BASELINE — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

记录时间：2026-11-30T18:14Z（WP0）

## Git 基线

- 仓库：WindWang2/webgis-ai-agent（origin: https://github.com/WindWang2/webgis-ai-agent.git）
- 主分支：master
- **origin/master = `316d8d1590c016150d586059d2f2f9ca004d6266`**（fetch --prune 后 rev-parse 实测，2026-11-30）
- 只读参考快照 master = `316d8d1590…`（任务书给定）→ **一致**，无需额外对账差异。
- vendor/pi submodule pin = `fb0fe823539f6d04850f6e34748c01f01f212e1f`（`git ls-tree origin/master vendor/pi` 实测一致；worktree 内 `git submodule update --init` 已检出，版本描述 v0.0.2-8750-gfb0fe8235，任务书标注 v1.7.0 以 tag 语义为准——**注意：git describe 显示 v0.0.2-8750-g…，与任务书"v1.7.0"标注不一致，如实记录，不影响 pin 一致性**）。
- 本线 worktree：`/home/kevin/projects/webgis/webgis-attribute-workbench-20261130T181419Z`
- 本线分支：`zcode/goal-gis-attribute-workbench-20261130-20261130T181419Z`（BASE = 316d8d159）

## PR / issue / branch 状态（gh 实测 2026-11-30T18:14Z）

- Open PR：**#2311**（02 线 generated-files lifecycle，head `zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z`，base master）。涉及共享文件：`app/main.py`、`app/tools/__init__.py`、`docs/api-docs.md`、`docs/integration/ownership.json`、`tests/quality/snapshots/openapi.json`、`frontend/messages/{en-US,zh-CN}/chat.json`、ADR-0320。
- Open issues：`gh issue list` 返回空（无输出行）。
- 近期 merged（去重相关）：#2303 spatial-query-views（ADR-0311）、#2302 carto-actionable-acceptance、#2300 temporal-network、#2301 pi-evidence-continuity、#2304 raster-cube（ADR-0312）、#2297 view history、#2285 linked exploration、#2291 survey sampling。
- 本批次其他线（20261130 批）：
  - 01 Pi capability epoch：local branch `zcode/goal-pi-capability-epoch-20261130-20261130T154817Z`（未开 PR）
  - 02 generated files：PR #2311 open
  - 04 carto direct authoring：local branch `zcode/goal-carto-direct-authoring-20261130-20261130T154958Z`（未开 PR）
  - 05 batch param：截至本次查询未发现对应分支/PR（gh pr list open 仅 #2311）——**标记为未验证项**，PR 前再 fetch 对账。

## ADR / migration 编号水位（实测）

- 已合并 ADR 最高 0312；#2311 open 已占 0313 → 本线动态分配时从 **0314 起**检测（PR 前重新核对）。
- `docs/integration/ownership.json` 的 `adr_watermark: 307` / `migration_watermark: 103` 与实际 ADR 目录（0312/0313）不完全同步，分配时以 `ls docs/adr` + open PR 实查为准。

## 环境与命令

- OS：linux 7.3.6-1-cachyos x64；shell zsh；git worktree 父目录 `/home/kevin/projects/webgis/`。
- 现存 worktrees ≥35 个（多条并行任务线），共享机器资源：构建用 `-j4` 上限、重型任务分时。

## 本线关键既有文件（初步勘察，详细见 RECON.md）

- `frontend/components/table/attribute-table-panel.tsx`（全文已读，306 行）：inline features 前 50 行猜列、MAX_COLUMNS=40、`Number(cellText)` 排序、haystack 过滤、自研 use-virtual-rows、selection-store publish/subscribe、resolveFeatureId。
- `planning/G24-MVT-AUTHORITATIVE-SELECTION/`（历史规划，含 INTERFACES.md）→ RECON 阶段核对实现现状。
