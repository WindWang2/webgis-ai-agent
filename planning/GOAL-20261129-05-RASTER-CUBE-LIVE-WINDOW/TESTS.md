# TESTS — GOAL-20261129-05（命令 / 结果 / 退出码）

环境：worktree `/home/kevin/projects/webgis/webgis-raster-cube-live-window-20261129T164158Z`，
分支 `zcode/goal-raster-cube-live-window-20261129-20261129T164158Z`，
HEAD 见各节标注；Python 3.12.15（uv venv + requirements.lock + requirements-dev +
ruff==0.16.8 + zarr==3.4.2 本地安装）；node v24.21.0 / pnpm 10.34.9。
环境变量：`JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development
LLM_API_KEY=test-key-not-real OMP_NUM_THREADS=1`（CI 同值）。

## 后端（pytest，默认 `--no-cov` 的快速轮；带 cov 的轮见下）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pytest tests/unit/cube_window -q` | **68 passed**（contract 24 / routes 8 / compare 11 / freeze 3 / tools 8 / acceptance 9 / review-fixes 5） | 0 |
| `pytest tests/unit/cube_window -q`（带 cov，门禁轮） | 68 passed（~85s，插桩开销） | 0 |
| `pytest tests/unit/raster_authoring tests/unit/test_raster_tile_service.py -q` | 98 passed + 1 failed（`test_mixed_map_export_service.py::test_png_real_rasterization` —— 基线既有，04 线制图导出版面敏感断言，BASE_SHA 实测复现） | 1 |
| `pytest tests/unit/raster_authoring tests/unit/lib/test_rs_cube_* tests/data/test_lakehouse_* tests/unit/test_raster_tile_service.py tests/unit/lib/test_geo_raster_v6.py -q` | 232 passed + 1 failed（同上基线） | 1 |
| `pytest tests/unit/test_capability_registry_parity.py -q` | 5 passed + 1 failed（26 条 issue 无一涉及本线工具；独立 reviewer 在 base `5c3d95a4f` 实测同集合） | 1 |
| `pytest tests/test_endpoint_scope_matrix.py -q` | 7 passed + 1 failed（本线 5 条 `/cube-window/*` 已登记；余 368 条为他线/基线债务） | 1 |
| `pytest tests/quality/test_api_compatibility.py -q` | 14 passed + 1 failed（BREAKING 变化指向 `mapspec/mutations` 的 `apply_trajectory_product` —— 02 线已合并代码与快照的既有漂移，非本线；本线新增端点纯 additive） | 1 |

基线对照（BASE_SHA 5c3d95a4f，未改码实测）：scoped（raster_authoring + rs_cube +
lakehouse + raster_sampling + tile_service）= 18 failed + 6 errors / 185 passed；
ruff repo-wide = 26 errors；manifest strict = 14 dangling；vitest 全量 =
53 failed / 6460 passed。本线之后：scoped 邻域仅剩基线 1 失败；ruff 本线文件 0
（rs_cube E741×5 + tests/** 20 项基线债务未动，raster_tile_service F401 已清）；
vitest 全量 52 failed / 6476 passed（失败集合 = 基线集合 − import-workbench 抖动）。

## 前端（vitest / tsc / eslint / playwright）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pnpm exec vitest run lib/map-kit/cube-live-window.test.ts lib/api/cube-window.test.ts components/sidebar/lakehouse` | **66 passed**（engine 9 / api 3 / panel 4 / 既有 lakehouse 组件 50） | 0 |
| `pnpm run test`（全量） | 6476 passed / 52 failed / 1 expected fail | 1（失败均为基线既有：map-panel 系 jsdom 超时、cartography-race、corpus.golden、i18n key-completeness、topology-workbench 等） |
| `pnpm run typecheck`（tsc + tsconfig.test.json） | 0 error（基线 outbox.test client_seq 错仍在 tests 档，非本线） | 1（基线） |
| `pnpm exec eslint <本线文件> --max-warnings 0` | 0 problem | 0 |
| `pnpm exec playwright test e2e/journeys/j31-cube-live-window.journey.ts` | **1 passed**（mock 档实测：describe→开窗→帧画布→时相滑条→跨时相比较） | 0 |

## 真实 Pi 旅程（opt-in）

`PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_cube_window_journey.py`
—— 门控：node + vendor 构建 + 显式 opt-in（缺一即 skip，绝不静默绿）。

**本地状态：not_run（环境阻塞）**。vendor Pi 已成功构建（pin `fb0fe82`，
entry=bundle，version=1.7.0）；本地无 Redis server → Pi writer gate
（`fail_on_degraded=True`）拒绝 turn → driver 增加进程内锁 seam（与
`tests/test_chat_api.py` 对同一 `session_lock_registry` 的 monkeypatch
惯例一致，只替代基础设施不替代 host/dispatcher）；seam 后 warmup 通过
（真实 vendor bridge 活），但 vendored agent 未把 stub 返回的
tool_search 调用回传执行。对照实验：既有已知良好的
`tests/integration/test_pi_g39_raster_sampling_journey.py` 在同环境同样
失败（本地 SQLite schema 缺列 → 持久化 INSERT 失败，execute 阶段全红）
—— 完整 Pi 旅程在本机不可完成系环境限制（无 Redis + 本地 DB schema），
非本线代码缺陷。nightly lane（quality-e2e.yml 配 redis:7-alpine service）
具备执行条件。

## 基准（J2）

`python scripts/bench_cube_live_window.py --repeats 3`（同机同数据同配置；
36 时相 × 64×64 chunk 8×8 labeled cube；4 视口序列）：

- 旧路径（全窗口 index 读）：median 474.69ms / 16384 cells / 峰值 RSS 0.52MB
- 新路径（viewport + 缓存 + 768 decimate）：median 247.25ms / 226 cells /
  4 缓存命中 / 峰值 RSS 0.29MB
- cells 比 1.38%（旧路径的 1/72）、墙钟 1.92×；样本 N=3 <10 → 只报中位数
  （不报 p95 —— 脚本与 PR 正文均披露）
- 证据：`planning/GOAL-20261129-05-RASTER-CUBE-LIVE-WINDOW/benchmark_results.json`
