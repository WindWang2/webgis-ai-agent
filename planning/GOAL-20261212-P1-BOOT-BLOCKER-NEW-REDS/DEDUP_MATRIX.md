# DEDUP_MATRIX ｜ GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS

与其他并行波次/近期已合并波次的占用面去重：

| 面 | 归属 | 本波动作 |
|---|---|---|
| `migrations/versions/0118_atlas_v5_workflow_v5.py`（仅布尔字面量） | 本波唯一所有者 | 修复 `is_latest = true` + 注释/docstring |
| `app/services/local_yearbook.py` | P3（新功能面）；本波仅 `:887` | 无改动（`:887` 已由 `fa0a010c4` 修复，ruff 实测 0） |
| `frontend/lib/map-kit/renderer.test.ts`（仅类型） | 本波唯一所有者 | 无改动（TS2339 已由 `3dd71c98d` 修复，typecheck/vitest 实测 0） |
| `tests/unit/api_contract/test_schemathesis.py`（allowlist 若需要） | 本波唯一所有者 | allowlist **未动**；改为 loader 预热 + timeout=60（根因是收集期超时，非端点失败） |
| `tests/benchmarks/test_planner_runtime_perf.py` 及被测路径 | 本波唯一所有者 | 测量加固（预热+GC+median-of-5，天花板不变） |
| `tests/benchmarks/test_job_runtime_perf.py`、`test_data_control_plane_v5.py`（aiosqlite 夹具 NullPool） | 无在途占用者；WP5 泄漏修复必要落点 | 仅加 `poolclass=NullPool`（对齐 `app/core/async_runner.py` #1437 既有纪律），在 PR body 披露 |
| P2 六分片残余测试 / harness / `docs/quality/SHARD_RED_LIST.md` | P2 | 未触碰 |
| P4 atlas/workflow 新功能文件 | P4 | 未触碰（`debt_ratchet` 的 +46 收敛因此不可在本波执行，见 DECISIONS D5） |
| P5 Pi 文件 / `app/tools/tool_catalog.py` 投影层 | P5 | 未触碰（性能审计确认 60 节点退化与投影层无关） |
| `requirements.lock`、派生文件、`scripts/refresh_derived_artifacts.py`、Mypy/Debt 棘轮、`CHANGELOG.md`、`.goal-loop-ledger.md` | 本波唯一所有者 | lock 刷新（fastapi 0.168.0）、派生文件收敛、棘轮基线更新、CHANGELOG 0.1.12、台账 +4 行 |
