# DEDUP_MATRIX — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

基线 `b828b3f90`。任务书边界与实际并行分支占用面分开核对；最终 diff 以工作树文件清单为准（未提交时 `origin/master...HEAD` 看不到工作树改动，不能作为唯一证据）。

| 面 | 所有者 | 本波是否触碰 | 说明 |
|---|---|---|---|
| `scripts/ci_queue_triage.py`、`docs/quality/MASTER_CI_STATUS.md`、`app/main.py` CORS 段、派生文件、`CHANGELOG.md`、`.goal-loop-ledger.md` | P1 | **否** | 最终注解转换已全部移出 `app/api/routes` 与 schema 输入；`CONTRACT_DRIFT_REPORT`/ledger 两项定向复跑 2 passed；P1 派生物零改动 |
| `python_exec` 文件与 `frontend/components/python-workbench/**` | P3 | **否** | master 既有 DTZ001（127cfde21/#2457）归属 P3，不越界修 |
| P3/P4/P5 journey 编号 `j82*`–`j85*` 与 registry 末尾条目 | P3/P4/P5 | **否（已避让）** | 扫描 P1–P6：P3 占 j82/j83、P4 占 j84、P5 占 j85；本波 journey 最终改号 **j86**，文件/注释/注册表/计划文档同步，Playwright 8.9s 绿 |
| `pi_turn_closing*`、`pi_post_dispatch`、`gis_harness/tool_map_product.py`、地图桥接与 `frontend/components/map/**` | P4 | **否** | j86 不触碰 map 组件源码；`approvals_countersign.py` 是 #2458 已合并文件，不在 P4 任务书占用清单 |
| `app/evaluation/**` 与评估面板 | P5 | **否** | 未改评估文件 |
| `model_runtime/tool_catalog.py`、`session_fork.py`、`scripts/pi_doctor.py` | P6（任务书列明） | **否** | 三个文件均未触碰 |
| `app/services/chat/pi_surface_budget_report.py`、`scripts/pi_tool_description_budget.py` | P6（实际分支另占） | **是，仅注解级 hunk** | P6 分支 `da7853583` 同样修改这两个文件；本波 hunk 仅为 `Dict[str, object]` 与函数注解。`git merge-tree`/cherry-pick 实测：报告文件自动合并；脚本仅 `_guardrail_check` 签名一处冲突，保留 P6 的 `_format_param_violation` 并采用 P2 的 `catalog: "ToolCatalog"` 即可。解决态已在 `/tmp/p2-merge-probe` 验证（10 passed + budget --check exit 0）；建议 P6 先合并、P2 后 rebase |
| 测试 harness 与共享 fixture | **本波** | 是 | `tests/test_runtime_chaos_plan_mode.py` 有界收敛窗；j86 journey + 注册表 |
| `docs/quality/SHARD_RED_LIST.md` | **本波** | 是 | WP7 重写 |
| `tests/quality/structural_baselines.json` | **本波** | 零改动 | 闸绿，无键变化 |
| `scripts/debt_ratchet_baseline.json` | **本波** | 是（2 键下调） | WP3：9530→9526、7.2→7.06；只减不增 |

开局 open PR：#2462。收尾实际并行 PR：#2463（P1）、#2464（P6）、#2465（P4）、#2466（P3）。本波与 #2462 零交集；P3 编号碰撞已消除；P6 实际文件重叠已实测合并冲突形状并披露。
