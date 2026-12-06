# PR: p1(GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET): CI 门禁与派生文件清零 + Debt Ratchet 全类别重锚与收敛 + CHANGELOG 0.1.8

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET`（P1 波次第 5 条）：在 CI/CD Pipeline 与 contract 工作流中清零「门禁与派生文件」类红灯，并一次性重锚 Debt Ratchet 债务基线（每类随之真实收敛 ≥10%）。前置：12-05 波次四目标已全部合并入 master；并行兄弟波次 P2/P3/P4/P5 各自持有文件所有权禁区（划分见 `planning/GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET/DEDUP_MATRIX.md`）。
- Baseline：`origin/master @ c8b93d7b4`（2026-12-06，执行时实测；与任务书快照比对：无漂移）。
- Dedup：与并行 open 分支零文件交集——`git diff --name-only origin/master` 全量 112 个文件逐一对照 P2/P3/P4/P5 禁区清单，0 命中；本波不触碰 `tests/benchmarks/**`（`test_partition_benchmark.py` 仅在契约测试中登记 lane，不改文件本身）。

**合并顺序：本 PR 必须先于其余 4 条并行 PR 合并**——其余波次的 Debt Ratchet 基线需以本 PR 重锚后的新基线（`scripts/debt_ratchet_baseline.json`）为起点，若后合并需以本 PR 为 rebase 基。

## 根因与证据（Problem Evidence）

1. **WP1 OpenAPI/scope 快照漂移**：`tests/quality/snapshots/openapi.json` 缺 `/api/v1/atlas/jobs/preview-grid`（POST，`app/api/routes/atlas_jobs.py` 已注册路由）→ API Compat Gate 红；`docs/dev/endpoint-scope-matrix.csv` 同步缺行。
2. **WP2 perf 覆盖契约失真**：`tests/test_ci_perf_coverage_contract.py` 两条子串断言（`'tests/quality' in _job_run_text("test-backend")`、`'tests/unit/test_*.py' in …`）失效的真因是 #2123 六分片穷举发现（`scripts/backend_test_shards.py --shard N` + manifest 驱动）——字面量文件清单从 workflow 文本消失，断言口径已过时；另有 3 个 nightly-only perf 文件（partition_benchmark / pi_capability_epoch_perf / typography_perf）未登记。
3. **WP3 安全锚点漂移**：`app/lib/quality/security_manifest.py` SEC-RT-01 impl 锚点仍指向旧实现位置，实际路径校验已迁至 `app/services/report_service.py::validate_report_path` → 安全回归门红。
4. **WP4 科学目录投影漂移**：`docs/science/ALGORITHM_CATALOG.md`（269 算法）与 `docs/science/BENCHMARK_MANIFEST.md` 落后于注册表实况（215 能力 / 274 算法）。
5. **WP5 g05 语料 pin 陈旧**：`tests/acceptance/gis_agent/fixtures/task_scenarios/scenarios.json` 中 f29-03-summary 的 pin 指向旧 fixture 状态（baeb9deda 诚话术修复未投影）。
6. **WP6 结构性能门超预算**：`tests/quality/test_structural_perf_gates.py` 指标越界（tool_catalog tier2 schema 体积与 analysis 域关键词触发面）。
7. **WP8 迁移测试 ResourceClosedError**：`tests/test_deploy_migration_wiring.py` 中 pg_indexes 查询在 `with engine.connect()` 块外使用 conn（#2362 引入的作用域缺陷），连接已归还即用 →红。
8. **WP9 台账/CHANGELOG 缺口**：CHANGELOG 无 0.1.8 节（应含 `c8b93d7b4..origin/master` 的 5 个 merge 条目）；`.goal-loop-ledger.md` 缺 12-05 波次 5 行完结补账。
9. **WP7 债务五类全面超基线**（`scripts/debt_ratchet.py measure` 实测）：frontend_explicit_any 434 / except_silent 503 / god_modules 22 文件 61,832 行 / unannotated_defs 2,445（9.58%）/ dict_str_any 12,191，均超旧基线。

## 改动清单（Architecture & Files）

**门禁与派生文件（WP1-WP6、WP8、WP9）**

- WP1：`tests/quality/snapshots/openapi.json` 由 `API_SNAPSHOT_UPDATE=1` 生成器刷新（+116 行纯加性、0 删除，仅 preview-grid 一条路径）；`docs/dev/endpoint-scope-matrix.csv` +1 行（POST preview-grid, gis:write）；字段契约与 api-docs 经 UPDATE 模式重写为字节一致。未手改任何派生快照。
- WP2：`tests/test_ci_perf_coverage_contract.py`——`NIGHTLY_ONLY_PERF_FILES` 登记 3 个 nightly-only perf 文件（带理由注释）；新增 `_backend_lane_discovered_modules()`：断言 `scripts/backend_test_shards.py --shard` 真实接线 + marker 排除口径 + importlib 加载分片脚本真实 `discover_modules()`，替换两条失真子串断言（**断言从字面量匹配升级为对发现集合的穷举等值断言，检查力增强而非弱化**）。
- WP3：`app/lib/quality/security_manifest.py` SEC-RT-01 impl 锚点迁至 `app/services/report_service.py::def validate_report_path` + 新增 import 别名锚点（`from app.services.report_service import validate_report_path as _validate_file_path`）+ 保留调用点锚点；`docs/quality/certifications/SECURITY_CONTROLS.md` 由 `gen_security_manifest.py` 重生成。
- WP4：`gen_science_catalog` + `gen_science_benchmark_manifest` 重生成 `docs/science/ALGORITHM_CATALOG.md`（+63）、`docs/science/BENCHMARK_MANIFEST.md`（+5）——注册表投影，无手改。
- WP5：`tests/acceptance/gis_agent/fixtures/task_scenarios/scenarios.json` g05 pin 重钉 1 行（f29-03-summary note，baeb9deda 的投影）。
- WP6：结构性能门**真实收敛而非抬基线**（`STRUCTURAL_UPDATE_BASELINES` 未动）：`app/services/tool_catalog.py` analysis 域关键词去裸词「分析」（窄化为结构化短语，带注释披露）、tier2 schema 预算 `_TIER2_SCHEMA_BUDGET_BYTES` 24KB→22KB（带注释）。
- WP8：`tests/test_deploy_migration_wiring.py` pg_indexes 查询移入 `with engine.connect() as conn:` 块内（带注释）；`alembic heads` 恰 1 个。
- WP9：`CHANGELOG.md` 新增 `## [0.1.8] - 2026-12-06`（5 条 = `git log --merges fdb208fb4..c8b93d7b4` 实测 5 个 merge，即上一个发布点 → 本波 baseline）；`.goal-loop-ledger.md` 追加 12-05 波次补账节（+18 行纯追加、0 改写）。

**债务收敛与重锚（WP7，全部为真实代码动作）**

- frontend_explicit_any 434→383：`frontend/test/__mocks__/maplibre-map.ts` mock 工厂接口化（`MockMaplibreMapShape`，vitest `Mock<>` 成员类型保 `.mock*` 助手 + `MockSourceDef/MockLayerDef/MockCameraOpts` 精确形状）+ 12 个测试文件类型化。仅测试文件，零生产前端代码。
- except_silent 503→442：61 处静默 except 补 `logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)`；异常类型零收窄、运行时控制流零变化。
- unannotated_defs 2,445→2,184：AST 引导批量注解 ~261 处（默认值/字面返回自动推断 35 + 逐函数证据注解）；pydantic 字段位、FastAPI 路由 handler 签名位一律不触碰；mypy 白名单 7 路径零改动。
- dict_str_any 12,191→10,769：37 文件 1,422 处 `dict[str, Any]`→`dict[str, object]`（AST 精确定位参数/返回/局部注解位；排除 pydantic/dataclass 字段位、`app/api/**` 路由签名位、mypy 白名单、并行禁区）。
- god_modules 22→19 文件 / 61,832→55,630 行，四次真实拆分（re-export 保持全部既有 import 路径）：
  - `app/lib/geo_analysis/spatial_regression.py`(2013 行) → 输入收敛簇 + GWR/MGWR 族入新 `app/lib/geo_analysis/gwr.py`；MGWR 常量随属主留 gwr，`GWR_FULL_SURFACE_MAX_N` 属主与 monkeypatch 接缝留 sr（gwr 经模块属性调用期解析，review P1-1 清偿），测试 monkeypatch 面同步迁移；
  - `app/services/mapspec/mutation_handlers.py`(2064 行) → temporal/frame handler 组入 `mutation_handlers_temporal.py`（registry 访问路径零改动）；
  - `app/api/routes/project.py`(2101 行) → 引擎/鉴权 offload 助手簇入 `_project_route_helpers.py`（`SessionLocal` 经路由模块属性解析，保住 #565 offload 契约的 monkeypatch 面）；
  - `app/services/session_data_redis.py`(2053 行) → ref-fetch 共享态入 `session_redis_shared.py`。

- 新增：`app/lib/geo_analysis/gwr.py`、`app/services/mapspec/mutation_handlers_temporal.py`、`app/api/routes/_project_route_helpers.py`、`app/services/session_redis_shared.py`、`planning/GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET/*`（7 份过程文档）。
- 修改：门禁/契约/派生文件 12 个；WP7 债务收敛 ~90 个（详见 `git diff --stat`）。

**重锚前后计数表（`scripts/debt_ratchet.py measure` 实测）**

| 类别 | 重锚前实测 | 旧基线 | 收敛后 | 收敛率 | 新基线 |
|---|---|---|---|---|---|
| frontend_explicit_any | 434 | 403 | **383** | −11.75% | 383 |
| except_silent | 503 | 491 | **442** | −12.13% | 442 |
| god_modules（文件数 / 行数） | 22 / 61,832 | 19 / 50,108 | **19 / 55,630** | −13.64% / −10.04% | 19 / 55,630 |
| assertless_tests | 68 | 110 | 68（不要求收敛，已低于旧基线 −38%） | — | 68 |
| unannotated_defs | 2,445 | 1,788 | **2,184** | −10.68% | 2,184 |
| unannotated_defs_pct | 9.58% | 10.81% | **8.55%** | — | 8.55 |
| dict_str_any | 12,191 | 7,086 | **10,769** | −11.66% | 10,769 |

每类新基线 ≤ 重锚前实测 × 0.9 验算：434×0.9=390.6 ✓ / 503×0.9=452.7 ✓ / 22×0.9=19.8 ✓ 且 61,832×0.9=55,648.8 ✓ / 2,445×0.9=2,200.5 ✓ / 12,191×0.9=10,971.9 ✓。baseline 一次性重锚（git 历史中 baseline 文件仅本波修改一次）。

**收敛清单（每类对应真实代码动作）**

| 类别 | 收敛动作 |
|---|---|
| frontend_explicit_any | mock 接口化 + 12 测试文件类型化（-51） |
| except_silent | 61 处补 debug 日志（不动异常类型与控制流） |
| unannotated_defs | ~261 处补注解（AST 批量 + 导入补齐） |
| dict_str_any | 1,422 处 → dict[str, object]（37 文件） |
| god_modules | 4 次真实拆分（-3 文件、-6,202 行） |
| 结构性能门 | 关键词窄化 + 预算 24→22KB（未抬基线） |

## 验证命令与输出摘要（Test Evidence）

关键 Oracle 验证连续两遍一致（第二遍于 review 后复跑，结果逐项相同）：

- `pytest tests/quality/test_api_compatibility.py tests/test_endpoint_scope_matrix.py tests/test_api_docs_drift.py tests/unit/api_contract/test_field_contract.py -q` → **29 passed**（两遍一致）
- `pytest tests/test_ci_perf_coverage_contract.py tests/quality/test_security_regression.py tests/unit/gis/test_foundation_v2_infra.py -q` → **149 passed**（两遍一致；WP2 43 + WP3 46 + WP4 60）
- `pytest tests/quality/test_structural_perf_gates.py tests/test_deploy_migration_wiring.py -q` → **33 passed, 1 skipped**（两遍一致；结构门 7 未抬基线 + 迁移 26）
- `pytest tests/acceptance/gis_agent/test_contracts.py -q` → **15 passed**（g05 pin）
- `pytest tests/unit/lib/test_spatial_stats_v3.py tests/unit/lib/test_geo_analysis_p3_review_fixes.py` 等 WP7 拆分目标测试 → 全绿（spatial 68 / mutation 113+1skip / redis 27 / project 路由与 master 逐失败一致）
- `python scripts/debt_ratchet.py check` → **退出码 0**（七项指标全部落在新基线上；两遍一致）
- `python -m alembic heads` → **恰 1 个 head**
- `ruff check app/ tests/ scripts/ main.py manage.py`（CI lint job 逐字同口径）→ **All checks passed!**（两遍一致）；另对本 PR 全部 90 个改动/新增 .py 单独跑 `ruff check` → **All checks passed!**（migrations/ 目录的既有 F401 在 gate 作用域外、为 origin/master 原样状态，非本 PR 引入）
- `git diff --check` → **0**（无空白错误）
- 前端：`pnpm run typecheck`（app + test 两套 tsconfig）→ **exit 0**；受影响 19 个 vitest 套件 → **244 passed**（两遍一致）
- 回归：全量验证中仅存基线既有失败（见 Out of Scope），已用干净 master 同口径复现确认与本波无关，本波零新增失败。
- 纪律：本地串行；后端带 `JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development LLM_API_KEY=test-key-not-real USE_REDIS=false`；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（与实现者分离；全量 diff 审读 + `debt_ratchet.py measure/check` 实测 + 抽样测试复跑 + master 逐点对照）；结论：**ACCEPT-AFTER-FIXES → P1 修复复验后终态 ACCEPT**（七维度核查与逐条清偿详见同目录 `REVIEW.md`）。
- 计数：P0 ×0 / P1 ×1 / P2 ×6 / P3 ×0
- 逐条清偿：
  - `P1-1 GWR 拆分破坏 GWR_FULL_SURFACE_MAX_N monkeypatch 接缝`（gwr.py 自持 20000 副本致 `tests/benchmarks/test_backend_scale_decisions.py` 的 `sr.*` patch 失效、backend 分片车道确定性红灯）→ app 侧修复：gwr.py 删除常量副本与 MGWR_MAX_N 重复定义，新增全注解 `_full_surface_max_n()` 经 spatial_regression 模块属性**调用期解析**（与 `_session_factory` 同款模式），4 处读点改走 helper；复验两遍：benchmark 契约测试 16 passed（修复前 FAIL）+ spatial 套件 53 passed + 合并复跑 69 passed + debt check exit 0（unannotated_defs 2184 不变）+ ruff 绿。
  - P2 ×6 均为已披露事项或流程性记录（三类基线宽于旧门禁的重锚理由、session_data_redis 拆分成色、tool_catalog 行为收窄、lifecycle 失败归属证据、一次性待提交史证明、提交排除环境噪音），逐条见 `REVIEW.md`，无需代码改动。
- 未清偿项：无。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：openapi.json **纯加性**（+116/0 删除）；SECURITY_CONTROLS.md / 科学目录为生成器投影；debt baseline 为门禁数据文件（check 通过）；前端仅测试文件；四次拆分全部经 re-export 保持既有 import 路径与 monkeypatch 面（`sr.MGWR_MAX_N`→`gwr_mod.MGWR_MAX_N` 仅为测试内部 patch 目标迁移，生产 API 零变化）；`dict[str, object]` 注解与 except 日志运行时行为零变化。
- 回滚开关：无 env/flag 开关；回滚方式 = revert 本 PR 单 commit（拆分模块与基线同 revert 即恢复旧结构）；债务基线如需单独回退：`git checkout <prev> -- scripts/debt_ratchet_baseline.json`（但将重新暴露已收敛债务的棘轮缺口）。
- 残余风险：WP8 修复的 PG 分支以 SQLite 全链验证（upgrade + 漂移比对 + 26 passed）+ 代码作用域论证（with 外使用 conn 是该异常的充分条件，CI 现场报错逐字吻合）；本地无 docker/PG server，PG 真值由 CI DB Migration Gate 最终裁决。
- 结构门两处收敛（关键词窄化、预算 24→22KB）均为行为面收紧：tier2 触发面变窄可能减少部分 analysis 域工具的自动下发——已由 tool-surface 相关测试覆盖（149 passed 组合内）。

## Out of Scope

- **仍属 P2 的分片红灯清单**（基线既有失败，干净 master 同口径复现确认（D7 佐证），两遍验收均原样 13 条，本波零新增、不归属本 PR）：
  - `tests/unit/test_audit4_catalog_and_discovery.py::test_tier2_domains_keyword_reachable`、`::test_finalize_display_reachable_for_mapspec_keywords`
  - `tests/unit/test_tier_guardrail_678.py::test_tier1_count_bounded`、`::test_schema_count_and_token_bound_for_typical_query`、`::test_dataset_domain_activatable_for_data_queries`
  - `tests/unit/test_geocompute_executor_v4.py::TestCheckpointAndPartialRerun::test_completed_nodes_reused_on_rerun`、`::test_param_change_invalidates_only_descendants`、`::test_stale_checkpoint_rejected_via_upstream_change`
  - `tests/unit/test_mapspec_store.py::test_validate_and_compile`
  - `tests/test_event_loop_offload_565.py::test_no_unused_depends_get_db_in_offloaded_routes`
  - `tests/unit/test_map_product_lifecycle_v2.py::test_rest_open_and_fork`、`::test_rest_merge_conflict_maps_to_409`、`::test_rest_rerun_requires_bound_run`
- P2/P3/P4/P5 兄弟波次各自禁区内的任何修复（划分见 DEDUP_MATRIX.md）。
- mypy 白名单扩展、pydantic 字段位/FastAPI handler 签名位注解（有校验语义，不触碰）。
- assertless_tests 收敛（重锚规则不要求；实测已低于旧基线 −38%）。
- PR 合并（任务书约定：不合并、不等线上 CI）。
