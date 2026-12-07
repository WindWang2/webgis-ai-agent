# DECISIONS — GOAL-20261206-P1

## D1（WP2）perf 文件 lane 归属：三个文件全部登记 nightly-only

- 实测未接线 perf-marked 文件为 3 个（目标书只列了 `test_partition_benchmark.py`，本地复现还有 `test_pi_capability_epoch_perf.py`、`test_typography_perf.py`——分别来自 GOAL-20261128-05 WP4、GOAL-20261130-01 WP6、制图排版测量基线）。
- 归属判定（逐文件）：
  - `test_partition_benchmark.py`：398 行真实 durable-job 分区 benchmark（7 fixture 族 × 3 迭代，墙钟/CPU/ru_maxrss 采样），**无阈值门**（头注自述"不伪造基线：测量值打印写入 PARTITION_BENCH_OUT"）→ 进 PR lane 只消耗 180s 预算不提供门禁信号 → nightly-only。
  - `test_pi_capability_epoch_perf.py`：1k 描述符 anchored 重编译墙钟预算（2.5s）+ 编译期间读路径 p95 ≤50ms —— 与既有 nightly-only 条目同类的墙钟断言 → nightly-only。
  - `test_typography_perf.py`：100/1k/10k 实测排版 p95 墙钟预算（10k 档 ≤10s）→ 同类 → nightly-only。
- 登记位置：`tests/test_ci_perf_coverage_contract.py` 的 `NIGHTLY_ONLY_PERF_FILES`（不改 tests/benchmarks/** 文件本身，不越 P2 行为修复权）。
- 不选「接入 PR lane」的原因：PR lane 语义是「快/结构性子集」，三个文件均为墙钟/全链测量类，进 PR 会引入共享 runner flake（同 `test_perf_harness_v2.py` 等既有登记理由）。

## D2（WP2）两条子串断言迁移到 #2123 穷举发现口径（目标书诊断修正）

- 目标书假设「#2361 apt 步骤导致 `_job_run_text` 子串失配」实测不成立：apt 步骤插在 test-backend/cartography-smoke/nightly-matrix，test-perf 无 apt；两条失败断言（`'tests/quality' in _job_run_text("test-backend")`、`'tests/unit/test_*.py' in ...`）失配的真因是 **#2123 的六分片穷举发现**（`python scripts/backend_test_shards.py --shard N` + `pytest @manifest`）——字面量文件清单从 workflow 消失。
- 修法（保留并强化断言目标，不删弱）：新增 `_backend_lane_discovered_modules()` —— 先断言 test-backend 仍经 `backend_test_shards.py --shard` 穷举发现 + marker 排除口径不变，再真实调用 shard 脚本的 `discover_modules()`，断言 `tests/quality/test_quality_scenario_corpus.py` 与 `tests/unit/test_network_issue600_need_paths_accumulation.py` 落在发现集合。比旧子串断言更强（目录 allowlist / --ignore 也会报红）。

## D3（WP3）SEC-RT-01 锚点更新到实现现状

- 实测：`app/api/routes/report.py:24` 现为 `from app.services.report_service import validate_report_path as _validate_file_path`（真实实现在 `app/services/report_service.py:125`）；download 路由调用点（原锚点）仍在。
- 更新：真实定义锚点指向 `app/services/report_service.py` + `def validate_report_path`；保留调用点锚点；新增 import 别名锚点（钉住「路由仍用同一 helper」的语义）；检查项不删除，描述话术同步。

## D4（WP5）g05 pin diff 审阅结论：有意变化

- pin diff 仅 1 行：`f29-03-summary` 的 note 从「区均网络成本（numerator=Σtotal_cost/count——均值非伪装率）」→「区均网络距离（numerator=Σtotal_distance_m/count，米；不是行程秒）」。
- 追溯：corpus.py 的该 note 由 commit `baeb9deda`（"fix(map): keep zone values, distance units, north letter, and city extent honest"）有意改为诚实话术（单位从成本改为距离/米）；pin 是 corpus 的投影，必须跟随。非误漂移。
- 与 12-05 P1 的 platform.py +24 工具无关联（该变化在 corpus 定义层，不在工具面）。

## D5（WP8）迁移测试连接作用域修复

- 根因：#2362（bc0cd95a0）上抬迁移水位时把 `pg_indexes` 查询写在 `with engine.connect() as conn:` 块外——连接在块尾已关闭，PG 分支（MIGRATION_DRIFT_DB_URL 路径）必然 `ResourceClosedError`。与目标书「连接被提前关闭」吻合。
- 修法：查询移入 with 块（同一连接上执行）；未改被测产品代码、未弱化漂移断言。
- 本地验证限制：无 docker / 无本机 PG server，PG 分支无法本地端到端执行；已（a）以代码作用域论证（with 外使用 conn 是该异常的充分条件，CI 现场报错与之逐字吻合）；（b）本地走默认 SQLite 路径全链验证 `alembic upgrade head` + 漂移比对（26 passed，upgrade 16s）；（c）`alembic heads` 恰 1 个。PG 分支真值由 CI DB Migration Gate 最终裁决。

## D6（WP9）CHANGELOG 0.1.8 与共享台账

- CHANGELOG `## [0.1.8] - 2026-12-06`：5 条 = `git log --merges --first-parent fdb208fb4..origin/master` 的 5 个 merge（#2362/#2361/#2360/#2363/#2364，组内按合并顺序，与 0.1.7 节实际排序惯例一致）。VERSION 文件历史停更（0.1.4），本波不动。
- 共享台账：一次性补记 12-05 五个 GOAL 目录（P1→#2362、P2→#2361、P3→#2360、P4→#2363、P5→#2364），5 行 = 无记录目录数，diff 仅追加（+18 行含节头与核验行）。

（WP6/WP7 决策见后续小节）

## D7（WP6）结构性能门：两手段收敛，不抬基线

- 增长来源审计（只读 subagent，三时点快照 54d2995e4/fdb208fb4/HEAD）：**12-05 五波无罪** —— no_domain 面名单在 fdb208fb4↔HEAD 逐名一致、字节还净降 85。真因：基线自 54d2995e4（11-02）未刷新 + `9faa0a7a3`（PR #1955，11-04）给 `DOMAIN_KEYWORDS["analysis"]` 加了裸词「分析」，此后 30+ 件 analysis 域 tier2 工具在「帮我分析一下…」弱信号首轮整体进入默认投影（tier2 23.5KB < 24KB 预算未触顶 → 全量入选）。
- 收敛手段（均只改 `app/services/tool_catalog.py`，非禁区；结构门 7 passed，等价测试集与 master 逐失败一致 = 零新增失败）：
  1. `DOMAIN_KEYWORDS["analysis"]` 去掉裸词「分析」（强词 工作流/坐标系/空间语义/analysis/workflow/CRS/spatial semantics 保留）→ no_domain 57625→34079 chars / 76→43 件。
  2. `_TIER2_SCHEMA_BUDGET_BYTES` 默认 24→22KB（`TOOL_SCHEMA_TIER2_BUDGET_KB` env 覆盖语义不变）→ network 58682→56125 / 64 件、multi 58623→56485。
- `STRUCTURAL_UPDATE_BASELINES=1` 未使用；`tests/quality/structural_baselines.json` 零改动。语义副作用如实披露：唯一以「分析」二字激活 analysis 域的首轮查询不再自动看到 webgis_analysis_workflow_* 等 tier2 工具（强词与 tier1 自救通道不变；恢复 tier1 需改 app/tools/** —— 并行波次占用）。
- 佐证边界：`tests/unit/test_audit4_catalog_and_discovery.py` / `tests/unit/test_tier_guardrail_678.py` 的 5 个失败在 master 原样存在（P2 分片红灯），本改动零新增。

## D8（WP7）Debt Ratchet 一次性重锚与收敛

- 重锚理由：基线自 2026-10-23（ea76c74c2）未重锚，12-05 P1 PR_BODY 记「已红 380 条横跨全类别」；本轮 `check` 实测 370 条。五类债务在占用禁区外各有充足可收敛面（审计报告：frontend 测试文件 354 处 any、非禁区 except 401-424、scripts+非禁区 app 未注解函数、dict_str_any 参数/返回/局部注解位 ≈ 万级、god 拆分有仓库先例）。
- 收敛动作（全部为真实减债，非基线挪动）：
  - frontend_explicit_any：mock 工厂接口化（`MockMaplibreMapShape`，vitest `Mock<>` 成员类型 + `MockSourceDef/MockLayerDef/MockCameraOpts` 精确形状）+ 12 个测试文件类型化（comparison/frames/navigation/code-block/label-editor/field-compute/map-studio/tool-call-card/flow-export/map-action-handler/heatmapCommands 等连锁修复）；tsc（app+test 两套 tsconfig）与相关 vitest 套件全绿。
  - except_silent：61 处静默 except 补 `logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)`（scripts 10 + artifact_cache 14 + worker/client 6 + main 6 + pi_native_surface 6 + georeferencing/jobs 6 + mapspec_to_svg 7 + temporal/profiler 6）；异常类型一律不收窄、运行时行为零变化。
  - unannotated_defs：保守自动注解（默认值/字面返回推断）35 + 逐函数证据注解（mvt/providers/gen_science_oracles/dataset_registry/turn_context_store/guardrail_middleware/exporter/execution_engine/spatial_tasks/distributed_lock/durable_blob_store/replayer + 路由文件的无装饰器 helper）≈ 200；pydantic 字段位/FastAPI handler 签名位绝不触碰；mypy 白名单 7 路径零改动。
  - dict_str_any：37 个文件、1422 处 `dict[str, Any]`/`Dict[str, Any]` → `dict[str, object]`（AST 精确定位：仅参数/返回/局部注解位；**排除** pydantic/dataclass 类字段位、FastAPI 路由签名位（app/api/**）、mypy 白名单文件、并行禁区）。`object` 是开放映射的诚实顶类型（读出值为 object，不得隐式当 any 用），运行时零变化；仓库已知 JsonValue 惯例（pydantic.JsonValue）仅在 JSON 投影位适用，泛化替换改用 object 避免对非 JSON 值（datetime 等）说谎。
  - god_modules：三次真实拆分 —— ① `spatial_regression.py`(2013) → 输入收敛簇+GWR 族入新 `gwr.py`（re-export 保 `sr.*` 路径；MGWR 常量随属主留在 gwr，测试 monkeypatch 面同步迁移）；② `mapspec/mutation_handlers.py`(2064) → temporal/frame handler 组入 `mutation_handlers_temporal.py`（mutation_registry 经 `_h._handle_*` 访问零改动）；③ `api/routes/project.py`(2101) → 引擎/鉴权 offload 助手簇入 `_project_route_helpers.py`（`SessionLocal` 经路由模块属性解析，保住 #565 offload 契约的 monkeypatch 面）。
- 验证：四组拆分/收敛各自的目标测试全绿（spatial 68、mutation 113+1skip、project 路由与 master 逐失败一致、redis 27）；`pnpm run typecheck` 绿；ruff 全绿。

### 重锚前后计数表（`debt_ratchet.py measure` 实测）

| 类别 | 重锚前实测（c8b93d7b4+并行禁区代码） | 旧基线 | 收敛后 | 收敛率 | 新基线 |
|---|---|---|---|---|---|
| frontend_explicit_any | 434 | 403 | **383** | −11.75% | 383 |
| except_silent | 503 | 491 | **442** | −12.13% | 442 |
| god_modules（文件数 / 行数） | 22 / 61,832 | 19 / 50,108 | **19 / 55,630** | −13.64% / −10.04% | 19 / 55,630 |
| assertless_tests | 68 | 110 | 68（不要求收敛，已低于旧基线 −38%） | — | 68 |
| unannotated_defs | 2,445 | 1,788 | **2,184** | −10.68% | 2,184 |
| unannotated_defs_pct | 9.58% | 10.81% | **8.55%** | — | 8.55 |
| dict_str_any | 12,191 | 7,086 | **10,769** | −11.66% | 10,769 |

每类新基线 ≤ 重锚前实测 × 0.9：434×0.9=390.6 ✓ / 503×0.9=452.7 ✓ / 22×0.9=19.8 ✓ 且 61832×0.9=55648.8 ✓ / 2445×0.9=2200.5 ✓ / 12191×0.9=10971.9 ✓。（baseline 命令实测 unannotated_defs=2184，较 2183 多 1 处来自拆分新模块，仍在预算内。）

## D9（review P1-1 清偿）GWR 常量接缝修复

- 独立 review 发现：gwr.py 自持 `GWR_FULL_SURFACE_MAX_N = 20000` 副本（sr 侧旧值 2000 成死代码）→ `tests/benchmarks/test_backend_scale_decisions.py` 的 `monkeypatch.setattr(sr, "GWR_FULL_SURFACE_MAX_N", 40)` 失效，该文件被 backend 分片穷举命中（mark=unit）→ test-backend 车道确定性红灯。
- 修复（app 侧，不动 tests/benchmarks/**）：gwr.py 删除常量副本与 MGWR_MAX_N 重复定义；新增全注解 `_full_surface_max_n()` 经 spatial_regression 模块属性调用期解析（与 `_project_route_helpers._session_factory` 同款模式，延迟导入避免 re-export 回环）；4 处读点改走 helper；sr 侧常量补属主/接缝披露注释。
- 复验两遍：benchmark 契约测试 16 passed（修复前 FAIL）；spatial 两套 53 passed；合并复跑 69 passed；debt check exit 0（新 helper 全注解，unannotated_defs 2184 不变）；ruff 三文件绿。
- 教训沉淀：模块拆分时「monkeypatch 接缝」是一等契约——常量属主必须跟随 patch 方（谁被 setattr 谁属主），实现体跨模块时用调用期模块属性解析，不得持有副本。
