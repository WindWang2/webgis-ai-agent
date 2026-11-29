# TESTS — GOAL-20261129-03

环境变量约定（所有命令同款）：`OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development LLM_API_KEY=test-key-not-real`，venv=worktree/.venv，pytest 统一 `--no-cov -q`（全量 lane 除外）。

## 基线（BASE_SHA = 5c3d95a4f，2026-11-29T14:xx UTC）

| 命令 | 结果 | 退出码 | 用时 |
|---|---|---|---|
| pytest tests/test_network.py tests/test_network_temporal_harness.py tests/unit/test_network_accessibility_v2.py tests/unit/test_network_analyst.py tests/unit/test_network_algo_hotspots.py tests/unit/test_network_centrality.py tests/unit/test_network_closest_facility_inputs.py tests/unit/test_network_dependency_catalog.py | **96 passed, 1 skipped** | 0 | 25.57s |
| pytest tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event | 1 failed（共享基线，非本线） | 1 | 23.40s |
| python scripts/check_tool_capability_conformance.py | pass/warning（无 fatal） | 0 | – |
| python scripts/check_generated_staleness.py | 漂移清单非空（共享基线） | – | – |
| python -c "import app.main"（默认 GIS_MANIFEST_STRICT=1） | STRICT-STARTUP-OK | 0 | <240s |
