# BASELINE — P3 Python 执行工作台 v2（2026-12-17）

- 基线：origin/master `b828b3f90`（2026-12-16，PR #2461 merge），开局实测无前移。
- worktree：`../wt-20261217-p3`，分支 `zcode/p3-python-workbench-v2-20261217-b828b3f9`。
- open PR：#2462（feat/qa-open-api-scenes，P 本目标之外的并行线，文件面不重叠）；open issues：0。
- 上游版本（v1，#2457 / ADR-0345）已落地面：
  - `app/api/routes/python_exec.py` 6 端点（2 POST / 4 GET），全部 `require_owned_session`；
  - `app/services/python_exec/{runner,runs,workspace,artifacts,staging,models}.py` + `_sandbox_entry.py`；
  - `python_exec_runs` 表（迁移 **0121**），状态闭词表 CHECK `running/succeeded/failed/cancelled/timeout`；
  - 前端 `frontend/components/python-workbench/**`（cell/outputs/run-history/run-status/workbench + cache）、`frontend/lib/api/python-exec.ts`、i18n `pythonWorkbench`（zh/en 同键集 73 行）；
  - 旅程 j78 / j79；测试 `tests/unit/python_exec/`（conftest + 5 文件）。
- v1 残余风险（PR_BODY.md:66）：① 同步执行模型排队等 workspace lock；② cancel 对已开跑进程不可中断（typed 409）。
- 领号：迁移 **0123**（`0123_python_workbench_v2`，down=`0122_ramp_editor_approval_countersign`），segments 已登记本分支；ADR 编号 **0348**（当前最大 0347）。
- 并行占用面（不可触碰）：P1 分诊脚本/MASTER_CI_STATUS/app.main CORS/派生文件/CHANGELOG；P2 六分片残余测试；P4 pi_turn_closing*/pi_post_dispatch/gis_harness.tool_map_product/地图桥接与 frontend/components/map/**；P5 评估文件；P6 Pi 预算与分叉文件。`workflow_compiler/**`、`workflow_runtime/**`、`frontend/components/workflow/editor/**` 只读消费。
