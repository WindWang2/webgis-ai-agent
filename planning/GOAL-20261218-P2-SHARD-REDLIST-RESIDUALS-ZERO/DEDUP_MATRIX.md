# DEDUP_MATRIX — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

与其他波次 prompt 的占用面互斥矩阵（本波 = P2 后端分片红灯清单残余归零）：

| 面 | 所有者 | 本波动作 |
|---|---|---|
| `.github/workflows/production.yml`、`contract.yml`、分诊脚本、派生文件、`CHANGELOG.md`、`.goal-loop-ledger.md` | P1 | 零接触 |
| #2469/#2470 文件面（`app/services/python_exec/runner.py`、`app/services/workflow_runtime/{driver,store}.py`、`app/services/jobs/store.py`）与安全测试 | P3 | 零接触（两 PR 已合并，但其文件面仍不碰） |
| `frontend/e2e/**`、`quality-e2e.yml` | P4 | 零接触 |
| 数据访问契约、PMTiles 元数据文件 | P5 | 零接触 |
| vendor pin、`scripts/pi_*`、`model_runtime/**`、`pi_rpc_client.py`、`pi_compat.py`、strict 工具清单 | P6 | 仅改与红灯用例直接相关的路径（错误会话 abort 标记清理路径）；其余不动 |
| `scripts/debt_ratchet_baseline.json` | P1（12-17 P2 已手术下调两键） | 仅 visual_evaluator 文件迁移路径等值迁移（8→8）；无上限上调/下调 |
| `tests/quality/structural_baselines.json` | 跨波门禁 | 本波零改动除非实测>基线需披露 |
| 本波作业面 | 本波 | 红灯相关产品/测试/fixture、`migrations/env.py`、派生文件、`docs/quality/SHARD_RED_LIST.md` 与本波 planning 目录；具体文件见 PR_BODY |

红灯清单 18 项与历史波的重复度：12-18 版清单即 12-17 P2 波产出，本波为其后续波；
10 项基线同红在 12-17 P2 波按文件所有权「不越界修」，本波为唯一所有者；
6 项分片级未复现项同上。与 12-16 版清单的 7 项已全部闭环（见 12-18 版 §三）。
