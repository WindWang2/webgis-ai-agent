# BASELINE — GOAL-20261130-04-CARTO-DIRECT-AUTHORING

采集时间: 2026-11-30 UTC, 主 checkout `/home/kevin/projects/webgis/webgis-ai-agent`

## Git / Pin 事实

| 项 | 值 |
|---|---|
| origin/master @ fetch | `316d8d1590c016150d586059d2f2f9ca004d6266`（与任务书 pin 一致） |
| vendor/pi gitlink @ origin/master | `fb0fe823539f6d04850f6e34748c01f01f212e1f`（任务书 pin 一致，v1.7.0） |
| worktree | `/home/kevin/projects/webgis/webgis-carto-direct-authoring-20261130T154958Z` |
| branch | `zcode/goal-carto-direct-authoring-20261130-20261130T154958Z` |
| submodule init | `git submodule update --init vendor/pi` → `fb0fe823539` 检出成功 |
| gh repo | WindWang2/webgis-ai-agent, PUBLIC, default branch master |

## PR / issue 状态（gh 实查 2026-11-30）

- open PRs: **0**（`gh pr list --state open` = []）
- open issues: 0（`gh issue list --state open` 无输出）
- 近期 merged（与本线相关）:
  - #2304 raster-cube（GOAL-20261129-05, line-05 前作）merged 2026-11-30T14:21
  - #2303 spatial-query（line-03 前作）merged 2026-11-30T01:51
  - #2302 carto-actionable-acceptance（**line-04 前作**：验收/诊断修复 authority）merged 2026-11-30T01:46
  - #2301 pi-evidence-continuity / #2300 network（同批其余线前作）
  - #2299 docs-showcase（当前主 checkout 所在分支，已合并）
- 同批 GOAL-20261130 其余线分支（本地已有、无新 commit，base=316d8d159）:
  - `zcode/goal-pi-capability-epoch-20261130-20261130T154817Z`（01 线）
  - `zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z`（02 线）
  - 03/05 线分支与 PR 尚未出现；PR 提交前必须重新 fetch 对账。

## 关键文件基线（main checkout == origin/master，diff 为空，已验证）

| 文件 | 行数 | 说明 |
|---|---|---|
| `app/lib/cartography/print_layout_schema.py` | 498 | print_layout.v1 作者模型（关闭词表, extra=forbid）|
| `app/services/print_layout_authoring/service.py` | 706 | UI/Pi 唯一共用入口; propose/apply/preview/submit_export/templates |
| `app/services/print_layout_authoring/operations.py` | 419 | 17 个封闭操作 set_frame/align/distribute/...；锁收口 `_assert_locks_preserved` |
| `app/services/print_layout_authoring/units.py` | 130 | mm/pt/logical px/viewBox/采样 px 单一换算源; PX_PER_MM=4 |
| `app/services/print_layout_authoring/validate.py` | 221 | validate_authoring: 字体度量/图例完整性/map_slot fit/页册 |
| `frontend/components/workbench/print-layout-panel.tsx` | 594 | 现有纸面预览: SVG + 绝对定位 button 组件框; 数值编辑; 无拖放 |
| `frontend/lib/print-layout/contracts.ts` | 380 | TS 镜像 + reducer (generation guard, draft/committed) |
| `frontend/lib/print-layout/api.ts` | 162 | REST 客户端 |
| `frontend/lib/print-layout/units.ts` | 83 | units.py 镜像（golden 对拍） |

## 结论

- G34 服务/操作/锁/CAS 面完整；直接交互（拖动/resize/吸附/键盘 nudge）在 UI 层缺失——`print-layout-panel.tsx` 组件框是纯 click-select button。
- Agent 编辑 context（当前选中/页/frame 投影）待普查（Explore agent 进行中）。
- 基线命令快照（进入 WP1 前补跑）：见 TESTS.md。
