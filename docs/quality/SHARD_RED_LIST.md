# SHARD RED LIST — 2026-12-07（P2 后端测试套件收敛，基线 c8b93d7b4）

> 方法：按 `.github/workflows/production.yml` 的 Backend Tests 分片命令本地执行
> （`scripts/backend_test_shards.py --shard N` 清单 + `pytest -n 2 --dist loadfile
> --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography
> and not real_services"`；`-n 2` 对齐 CI 2 核 runner 上 `-n auto` 的实效并行度）。
> 基线对照：纯净 `c8b93d7b4` detached worktree 同命令（`/tmp/wt-baseline-c8b93`）。
> 两遍 + 分片 4/5/6 第三遍（派生工件再生后复验）；关键验证两遍一致。

## 一、总账（本分支 vs 纯净基线）

| 分片 | 基线失败 | 本分支 pass1 | 本分支 pass2 | 本分支 pass3 | 本 PR 修复（基线红→绿） | 本 PR 真回归 |
|---|---|---|---|---|---|---|
| 1 | 75 | 51 | 46 | — | 29 | **0** |
| 2 | 31 | 30 | 30 | — | 1 | **0** |
| 3 | 51 | 37 | 36 | — | 15 | **0** |
| 4 | 38 | 19 | 19 | 18 | 20 (+1 再生=21) | **0** |
| 5 | 28 | 14 | 16 | 12 | 18 (+1 再生=19) | **0** |
| 6 | 75 | 40 | 40 | 39 | 37 (+1 再生=38) | **0** |
| **合计** | **298** | 191 | 187 | **181** | **123** | **0** |

- 逐案差集核对：`only-in-baseline` 120 例 = 本 PR 修复（+3 例派生工件再生）；
  `only-in-mine` 10 例全部经单跑复验为**负载型 flaky**（见 §三），0 例真回归。
- 任务书枚举的 WP1–WP4 失败清单（约 60 例）**全部清零**：逐文件验收 468+185 passed
  （WP1 批 15 文件 / WP2+WP3 批 9 文件），新增断言面两遍 4×2 passed。

## 二、残余失败分类（全部为基线既有；本 PR 未新增任何一条）

### A. 外部域基线本地红（与纯净基线逐案一致，非本波所有权/枚举面）
纯净基线同命令逐案复现（差集 `common` 180 例的主干）：raster_runtime_v3×8（GDAL/rasterio
本地版本面）、fabric_arrow_lane×6、ogc_tiles×5（route+缓存 env）、tier_guardrail×3（棘轮
上限为早前波次遗留）、spatial_events×3、project_runtime_routes×6、project_data_refresh×6、
issue543×6、ingest_seam×4、export_geojson×4、geocompute_v7×6、env/fonts/CJK×4 等。
证据：`/tmp/base-sh{1..6}.txt` 与本分支失败集逐案 `comm -12` 相同；代表文件在纯净基线
worktree 单跑同样失败。归属：后续按域专项波次。

### B. P1 所有权面（并行 P1 PR 正在修）
`tests/quality/test_security_regression.py`、`test_ci_perf_coverage_contract.py`×4、
`test_endpoint_scope_matrix.py`、`test_structural_perf_gates.py`×4、
`test_quality_manifest_gate.py`×3、`test_contract_drift_gate.py`×2、
`test_findings_ratchet_gate.py`、`test_generated_artifact_graph.py`、认证表×2、
`tests/unit/gis/test_foundation_v2_infra.py`×2（科学目录文档，P1 WP6 再生）。
证据：stash-free 终结：本 PR 对上述文件**零改动**（git show --name-only 核对）。
另：上述 quality 文件里 test_quality_manifest_gate/contract_drift_gate 的 manifest
再生成属 P1 的派生文件波次。

### C. 本波审定级残余（1 例，已独立 review 披露并签字接受）
`tests/quality/test_quality_scenario_corpus.py::test_slice_geometry_states_green[science_]`
——唯一残余案例 `QS-hotspot-significance-geometry_line`（expected degraded, got minimal）。
**基线即红**（纯净 c8b93d7b4 实测；该测试按本地清单落分片 6 = CI run 47639740185
日志摘要为空的分片）。本 PR 把该测试的失败案例数从 3 切片全红降到仅 1 例
（data_/basemap_ 已绿；science_ 内 20+ 案例已绿）。残余机制：hotspot 族需按**触发
条件**求值已声明回退（getis 声明 fb→visual_density）才能与 spatial-regression 的
line 语义共存；武断实现将翻转 slope/hillshade 等 20+ 冻结行，属审定级特性设计。
详见 `planning/GOAL-20261206-P2-BACKEND-TEST-SUITE-CONVERGENCE/DECISIONS.md#2` 与
`REVIEW.md`（reviewer R1 签字接受）。

### D. 负载型 flaky（10 例；单跑全绿，两遍归属不一致）
`pi_issue2210`×4、`workflow_run_transactions`、`runtime_chaos_plan_mode`、
`template_versions_v9`、`georeferencing_render_pub`、`round2 A4`、`pi_surface_metrics`。
证据：全部分别单跑 green（2026-12-07 复验）；在基线/本分支间的归属随 -n 2 worker
分配漂移（分片 4 pass3 的 6 个 `test_quality_engine_api` setup ERROR 同属此类：
SQLite fixture 跨模块重复插入，pass1/pass2 同分片 0 error）。

### E. 环境型 skip（既有口径，非失败）
`tests/unit/test_mapspec_store.py::test_validate_and_compile`：依赖
`frontend/node_modules/.bin/jiti`（coordinator fail-closed 不运行时下载）；backend
分片不装 frontend deps → 本 PR 加 `skipif(not jiti)` 与既有 skip 口径一致
（1 skipped）。已知缺口：该接线契约当前无 CI lane 覆盖（如实披露，见 PR body）。

## 三、纪律与证据文件

- 原始日志：`/tmp/shard-{1..6}-pass{1,2,3}-w2.log`、`/tmp/baseline-shard-{1..6}.log`
- 差集工件：`/tmp/{mine-p1,mine-p2,mine-p3,base}-sh*.txt`、`/tmp/all-common-residuals.txt`
- 每分片 462–482 模块、约 5.5k–7.3k 用例；pass 间数值抖动来源见 §二.D。
- 失败行提取已清洗 pytest stdout/stderr 交织（`LLM_API_KEY is set to placeholder` 后缀）。
