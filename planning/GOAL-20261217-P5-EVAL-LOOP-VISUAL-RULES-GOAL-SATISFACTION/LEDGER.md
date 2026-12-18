# LEDGER — P5

- 2026-12-17 setup：创建 worktree/branch；pnpm install exit 0；pip install exit 0；两段只读审计完成；WP1 数据流图落盘。
- 2026-12-17 WP1：`ruff check app/ tests/ main.py manage.py` 在当前基线复测 exit 1，唯一失败仍为 `tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001；确认是 P3 占用面既有债，不修改该文件。
- 2026-12-17 WP2：先把 `visual_evaluator.py` 迁移为 package 外壳（公开 import 不变），新增 `rules.py` 五项确定性检查；21 个三态/投影单测通过，既有 `test_visual_judge_selfheal.py` 33 个回归通过，定向 ruff 0。
