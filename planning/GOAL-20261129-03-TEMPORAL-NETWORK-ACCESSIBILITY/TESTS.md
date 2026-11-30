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

## 本线新增测试（全绿，截至 commit e232329a3）

| 文件 | 覆盖 | 结果 |
|---|---|---|
| tests/unit/test_temporal_network_models.py | 时间口径/FIFO 资格/窗口/容量/时段契约 | 29 passed |
| tests/unit/test_temporal_gtfs_import.py | GTFS 合法组合 + typed 拒绝 + zip 安全 | 23 passed |
| tests/unit/test_temporal_td_dijkstra.py | 手算 + 时间展开 oracle + FIFO 变异性质 | 10 passed |
| tests/unit/test_temporal_csa.py | 错过班车/换乘等待/跨午夜/腿数约束 + 时间展开 oracle 对拍 | 8 passed |
| tests/unit/test_temporal_multimodal.py | 步行接驳/站点绑定/typed 快照拒绝/几何装配 | 6 passed |
| tests/unit/test_temporal_accessibility.py | 两窗口全手算/营业切换/容量压力/分区/transit 覆盖骤降 | 8 passed |
| tests/unit/test_temporal_durable.py | cache 指纹敏感性 + eager worker e2e + 幂等 | 13 passed |
| tests/unit/test_temporal_tools.py | 工具面经 registry 真实调用（inspect/route/accessibility 双路径） | 10 passed |
| tests/test_temporal_journeys.py | **J1** 8:00 vs 8:20 最优切换/错过班车/跨午夜/换乘等待；**J2** 成都合成 8 需求点手算+营业/容量切换+transit 骤降；**J4** 非法 GTFS/non-FIFO/超规模/会话隔离/取消终态 | 13 passed |
| frontend/lib/api/temporal-network.test.ts | 客户端参数透传/错误信封/钟面格式化 | 5 passed |
| frontend/components/network/temporal-network-panel.test.tsx | 选层→计算→legs 表/typed 错误/不可达诚实态 | 4 passed |

## 全量回归

- temporal 全套 9 文件: **107 passed**（7.95s @ commit 8f984bf38）
- 静态网络基线回归: **54 passed**（test_network*.py 4 文件，行为不变）
- 前端 vitest 新增 9 passed；eslint（本线文件）0 错；typecheck（本线文件）0 错

## 仓库级门禁（@ commit 408d99b09 / 454f8ccb7）

| 门禁 | 结果 | 基线对照（主 worktree @ 567786f57） |
|---|---|---|
| mypy | **Success: no issues found in 38 source files** | – |
| import boundaries | OK | – |
| debt_ratchet | FAIL（god_modules: advanced_spatial/registry/remote_sensing） | **同 FAIL（逐一复现）→ 共享基线** |
| dependency bounds | FAIL（pandas/sqlalchemy 上界） | **同 FAIL → 共享基线** |
| next build（pnpm run build） | **exit 0** | – |
