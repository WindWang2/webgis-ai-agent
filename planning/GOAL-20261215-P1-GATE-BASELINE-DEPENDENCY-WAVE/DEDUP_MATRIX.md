# DEDUP_MATRIX — GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE

- 开工时 `gh pr list --state open` = 0、`gh issue list --state open` = 0：无重叠 PR/issue。
- 并行波占用面（本波零改动逐项核对见下表）；`git diff --name-only origin/master...HEAD` 终验见 PR_BODY。

| 面 | 所有者（并行波） | 本波触碰？ | 说明 |
|---|---|---|---|
| 六后端分片残余测试、harness、`docs/quality/SHARD_RED_LIST.md` | P2 | 否 | 分片红灯不在本波 20 行实测表内（属分片面），BASELINE 已注明归 P2 |
| `app/api/routes/python_exec*.py`、`app/services/python_exec/**`、`frontend/components/python-workbench/**` | P3 | 否 | — |
| `atlas_batch/**`、`workflow_runtime/**` 审批段、`frontend/components/{atlas,workflow}/**` | P4 | 否 | WP7 触及的 `workflow_runtime` dict_str_any 计数仅作归因，未改该目录任何文件 |
| `model_runtime/**`、`pi_*`、`tool_catalog.py` | P5 | 否 | 结构性能门增长源（#2446 工具 schema）按门禁协议改基线文件，不碰工具本体 |
| `tests/test_generated_files_journeys.py`、`tests/unit/test_data_fabric_pagination_contract.py` | （已合并波 #2444/#2446 交付物，无活跃占用者） | 是（WP7 assertless 清偿） | 只补直接断言，不改测试语义 |
| `tests/unit/chat/test_session_fork_tree_endpoint.py`、`tests/unit/test_pi_continuation_restore.py` | （已合并波交付物，无活跃占用者） | 是（WP1 Ruff F401 清偿） | 删除函数级死导入 ×4（review 独立核实作用域内零引用）；`test_pi_*` basename 不落入 P5 的产品文件 glob `pi_*`，review 结论：不构成占用越界 |
| `frontend/lib/map-commands/layerCommands.test.ts` | （已合并波交付物，无活跃占用者） | 是（WP7 any 清偿） | 只摘冗余回调注解 + 1 处结构类型 |
| `app/lib/cartography/semantic_checks.py`（+# 新文件 `semantic_checks_color.py`） | （#2446 交付物，无活跃占用者） | 是（WP7 god_modules 拆分） | re-export 保持调用面不变 |
| `app/lib/cartography/label_template.py`、`app/services/local_cartography/qa.py`、`app/services/llm_result_formatter.py` | （已合并波交付物，无活跃占用者） | 是（WP7 dict_str_any 具名化） | 注解级修改 |
| `tests/unit/core/test_rate_limit_envelope.py`、`app/main.py`（仅 RateLimitMiddleware 段） | 无（P3-3 移交项归本波） | 是（WP6） | `app/main.py` 改动限于 429 分支段 |
| `requirements.txt`、`requirements.lock`、`pyproject.toml`（依赖声明两行） | 本波唯一所有者 | 是（WP2） | pandas/dateutil 上界恢复 + lock 重编译 |
| `tests/unit/test_model_catalog_drift_check.py` | 本波唯一所有者 | 是（WP4） | 一行修复 |
| `tests/quality/structural_baselines.json`、`scripts/gen_frontend_behavior.py`、派生文件 | 本波（基线/派生面） | 是（WP1/WP5） | 门禁协议内刷新 |
| `CHANGELOG.md`、`.goal-loop-ledger.md`、`planning/GOAL-20261215-P1-*/` | 本波唯一所有者 | 是（WP8/WP9/记账） | 只追加（台账） |
| `frontend/pnpm-lock.yaml` | 仅校验（任务书：除非再次缺失 overrides） | 否 | `--frozen-lockfile --lockfile-only` exit 0、零 diff（#2455 已恢复 overrides） |
| `.github/workflows/production.yml` | 本波（仅限流可观测所需最小改动） | 否 | WP6 全部落在中间件与测试，无需动工作流 |
