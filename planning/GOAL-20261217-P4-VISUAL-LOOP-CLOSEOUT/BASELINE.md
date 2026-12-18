# BASELINE — GOAL-20261217-P4-VISUAL-LOOP-CLOSEOUT

- 基线：origin/master `b828b3f90`（2026-12-16，Merge PR #2461 qa 视觉闭环 V2）
- worktree：`/home/kevin/projects/webgis/wt-20261217-p4`，分支 `zcode/p4-visual-loop-closeout-20261217-b828b3f9`
- venv：`.venv`（uv，Python 3.12）；前端：pnpm --frozen-lockfile 已装

## 开局三读结论（2026-12-18）

1. **master**：`git log origin/master --first-parent -25` 头部即 `b828b3f90`（#2461），与任务基线一致，无前移。
2. **open PR/issues**：#2463（P1 线：分诊脚本、MASTER_CI_STATUS、CORS、CHANGELOG）、#2462（qa-openapi 线）。open issues = 0。P1 占用面与本目标所有权文件零交集。
3. **#2461 PR 正文**（gh pr view 2461）：
   - 十大场景：8 过（带残留）；Case 9（OD 流向）未过——取景建议（`viewport_hint` + `next_action`）7 轮里只有 2 轮被模型照做，收口校验 `viewport_status: repairable` 也不修；Case 10（供需）部分通过——比例圆最后一步被收尾窗口拦（剩 70s 两次）、表达被做成比值/在校生数填色。
   - 三项待决项（正文「需要评审方决定」3、4 条 + 已知未达成 3）：阈值调 0.85 还是关窗口；Case 9 取景是否宿主执行；Case 10 表达选择。本目标全部按「宿主执行 + 0.85 + 表达约束」方向收尾。
   - 其 planning 目录未入库（QA 工件本地留存），十大场景定义以 PR 正文表格为准。
4. **ADR**：当前最大 0347；ADR-0299（FrameProductContract）、ADR-0308（续作检查点）已读。本目标用 **0349**（P3 用 0348）。

## 关键代码锚点（任务给定，待 subagent 审计细化）

- `app/services/chat/pi_turn_closing_window.py:35` `DEFAULT_SOFT_FRACTION = 0.75`
- `app/services/gis_harness/tool_map_product.py:199` `subject_viewport_hint`；`:1447` 提示文本
- `app/contracts/map_commands.py:75` `zoom_to_bbox` 已注册
- 前端执行：`frontend/lib/map-commands/**`
- stub 旅程夹具参照：`tests/integration/test_pi_stub_llm_journeys.py`

## 所有权（本目标唯一所有者）

`app/services/chat/pi_turn_closing_window.py`、`app/services/chat/pi_turn_closing.py`、`app/services/chat/pi_post_dispatch.py`、`app/services/gis_harness/tool_map_product.py`、`app/lib/runtime/next_action.py`、地图命令桥接中执行 `zoom_to_bbox` 的后端下发路径、`frontend/lib/map-commands/**`、`frontend/components/map/**`、`tests/integration/visual_scenarios/**`（新建）、`frontend/e2e/journeys/j84-*.ts`、`frontend/e2e/helpers/registry.ts`（末尾 1 行）。

**禁区**：`index.mjs`、`model_runtime/tool_catalog.py`、`session_fork.py`、`scripts/pi_doctor.py`、python_exec 文件、`app/evaluation/**`、`CHANGELOG.md`、P1/P2 占用文件（MASTER_CI_STATUS、app/main.py CORS 段）。
