# DEDUP_MATRIX — GOAL-20261217-P4-VISUAL-LOOP-CLOSEOUT

| 占用方 | 占用文件 | 与本目标交集 | 处置 |
|---|---|---|---|
| P1（#2463 open） | 分诊脚本、`docs/quality/MASTER_CI_STATUS.md`、`app/main.py` CORS 段、`CHANGELOG.md` | 无 | 不碰；rebase 时以对方为准 |
| P2 | 六分片残余测试与 harness、结构性能基线 | 无 | 不碰 |
| P3（ADR-0348） | `python_exec` 文件 | 无 | 不碰 |
| P5 | `app/evaluation/**`、评估面板 | 无 | 不碰 |
| P6 | `model_runtime/tool_catalog.py`、`session_fork.py`、`scripts/pi_doctor.py` | 无 | 不碰；pi_doctor 只跑不改 |
| #2461 线（feat/qa-visual-autofix） | 已合并 b828b3f90 | 本目标直接建在其上 | 若再有新 PR 以该线为准，rebase 保留双方 |
| #2462（feat/qa-openapi-scenes） | 本会话当前分支的 qa-openapi 线 | 无所有权交集 | 无需处理 |

ADR 编号：最大 0347；P3→0348；**本目标→0349**；P5→0350、P6→0351（后续顺延并在各自矩阵记录）。
