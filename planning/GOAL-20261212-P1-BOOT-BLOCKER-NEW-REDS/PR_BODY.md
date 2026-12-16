# PR: p1(GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS): 启动阻断与新增红灯清零——P0：0118 迁移 Boolean 字面量 + Schemathesis loader 超时 + 性能门测量加固 + Lockfile 新鲜度根因 + 棘轮复核 + CHANGELOG 0.1.12

**P0 修复，合并顺序：本 PR 最先**（0118 迁移在 PG 上 `DatatypeMismatch` 使全新环境 `alembic upgrade head` 失败、生产入口脚本拒绝启动；DB Migration Gate 与 Real Services Smoke 同源红）。

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL 任务书（2026-12-12 P1，基线 `55aff956c`）——九个工作包：WP1 P0 迁移修复、WP2 Ruff F601、WP3 前端 TS2339、WP4 Schemathesis fuzz 分片、WP5 性能回归、WP6 Lockfile 新鲜度根因、WP7 派生文件复核、WP8 Mypy/Debt 棘轮、WP9 CHANGELOG 0.1.12 + 台账补账。
- Baseline：`origin/master @ 55aff956c`（2026-12-12，#2415 合并后；与任务书快照比对：无前移，全程未 rebase 漂移）。
- Dedup：open PR / issue 均为 0。WP2（`local_yearbook.py:887` F601）与 WP3（`renderer.test.ts` TS2339）在本基线内已被 #2414（`fa0a010c4`）/ #2415（`3dd71c98d`）预先修复——本波零改动、以门禁命令实测为口径（见 DECISIONS D6）。CI 证据：run 48934269115 / 48934269141（`ec60e6d2`）+ 48978349469（`777109433`）交叉确认。

## 根因与证据（Problem Evidence）

1. **P0 迁移**：`migrations/versions/0118_atlas_v5_workflow_v5.py:83`（基线行号）`UPDATE atlas_templates SET is_latest = 1 WHERE is_latest IS NULL`，而列是 `sa.Boolean()`（:63，模型 `app/models/atlas_template.py:65`）——PostgreSQL 报 `psycopg2.errors.DatatypeMismatch: column "is_latest" is of type boolean but expression is of type integer` → CI 日志 `[docker-entrypoint] alembic upgrade head failed … FATAL: schema migration failed`。SQLite 类型亲和静默通过，本地链路不可暴露。
2. **Schemathesis**：非端点失败——`schemathesis` 4.35.3 ASGI transport 硬编码 10s 读超时（`schemathesis/core/transport.py:53 DEFAULT_RESPONSE_TIMEOUT = 10`），`/openapi.json` 冷生成已涨到秒级（863 paths / 996 schemas；一个月前 394 paths），3.12 runner 上越过 10s 线 → `LoaderError` 在**模块收集期**炸掉整个文件（run 48978349469 job 150644968107 与 run 48934269141 job 150505852796 双证同型）。allowlist 5 端点零失败（未及 fuzz）。同 run `contract (3.13)` 通过同一 commit。
3. **性能门**：`tests/benchmarks/test_planner_runtime_perf.py:188` 单发冷计时 571.400ms > 200ms——被测路径 `git diff 9cbe6c06b..ec60e6d24` **零改动**（plan_graph / capability_registry / planner_runtime 均未变），本地同 commit 暖态中位 1–2ms：共享 runner 上 130 个 perf 测试后累积 200+ aiosqlite worker 线程 + 大堆，GC/调度尖峰落进单发窗口即离群。`RuntimeError: Event loop is closed` 为既有泄漏（绿 run 同样存在）：QueuePool 连接跨测试滞留，worker 线程对已关闭 function 级 loop `call_soon_threadsafe`。
4. **Lockfile**：第三次红同 12-10 P1 D5 根因——上游 PyPI 发版时间耦合：lock 于 `69fded76b`（12-12 02:25）刷新后 fastapi 0.168.0 上线，重编译解析漂移。本地复现（uv==0.13.1 + `--python-version 3.12`，CI 等价）：`diff -I '^#'` 唯一漂移行 `fastapi==0.167.0 → 0.168.0`；`git diff 19c9039c5..origin/master -- requirements.txt` 为空。

## 改动清单（Architecture & Files）

- **WP1**：`0118` 的 `is_latest` 回填改布尔字面量 `true`（两方言等价）+ 方言陷阱注释 + docstring 同步；downgrade 经审计无同类问题。全量审计（subagent + `rg -n "SET [a-z_]+ = [01]" migrations/versions/`）修复后仅剩 `0118:82 version = 1`（`sa.Integer()`，合法）——**12 月迁移 Boolean 整数字面量为 0**。
- **WP4**：`tests/unit/api_contract/test_schemathesis.py` 收集期预热 `fastapi_app.openapi()`（FastAPI 首调后缓存，GET 毫秒级命中）+ `from_asgi(..., timeout=60)` 覆盖默认超时。allowlist 未动、无生产代码改动。
- **WP5**：`tests/benchmarks/test_planner_runtime_perf.py` 三个 60 节点测试（scaled/cascade/fan-in）统一「预热一次 + `gc.collect()` + 5 次中位数」，天花板 200/400/400ms 不变、行为断言逐字节保留（对齐同文件既有 median-of-50 范式）；`tests/benchmarks/test_job_runtime_perf.py` + `tests/benchmarks/test_data_control_plane_v5.py` 的 aiosqlite 引擎加 `poolclass=NullPool`（对齐 `app/core/async_runner.py` #1437 跨 loop 既有纪律）——此两文件是泄漏唯一根因落点，属 perf lane 共享车道最小接触（仅 poolclass + 注释），已与 P2 边界核对（不在六分片残余测试面）。
- **WP6**：`requirements.lock` 经既有 `refresh_derived_artifacts.py --lock` 刷新——diff 仅 fastapi 一行（加性，无包增删）；`--lock` 子命令本身为 12-10 P1 已固化，本波复用零改动。
- **WP7**：派生文件按工具设计级联再生成（quality manifest → 账本 → RELEASE_READINESS → 账本复福），均为工具产物机械变化。
- **WP8**：`scripts/debt_ratchet_baseline.json` 外科手术更新：**下调** `frontend_explicit_any`（renderer.test.ts 1→0）、`except_silent`（runtime_manifest 1→0、geoparquet_adapter 6→0）、`unannotated_defs`（workflow_templates 4→0、scopes 13→0）、`unannotated_defs_pct` 7.25→7.20；**唯一上调** `dict_str_any` 9484→9530——按 12-09 P1 D3 先例披露式处理（增量 100% 来自已合并的 #2411–#2414 app/ 提交，12 个文件逐文件归因全部位于 P3/P4/P5 占用面，本波物理无法收敛；棘轮继续生效 >9530 即红）。`god_modules` 逐文件面原样未动（+118 总量在 slack 震荡带内，不吸收）。Mypy allowlist 棘轮：CI 钉版独立 venv（mypy==2.3.1）`Success: no issues found in 41 source files`。
- **WP9**：`CHANGELOG.md` 新增 `## [0.1.12] - 2026-12-12`：8 条 = `git log --merges --first-parent 19c9039c5..origin/master | wc -l`（8），新增「本地制图与年鉴修复」组（#2408–#2410）；#2408/#2409 与 0.1.11 的重复收录已在统计行披露。`.goal-loop-ledger.md` 纯追加 4 行（12-10 P2–P5 无记录 GOAL 目录）。
- 新增：`planning/GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）。
- 修改：上列 8 个文件 + 5 个派生文件（详见 `git diff --name-only origin/master...HEAD`）。

## 验证命令与输出摘要（Test Evidence）

- `DATABASE_URL=sqlite:////tmp/p1_fresh_test.db .venv/bin/python -m alembic upgrade head` → 全链 0112→0118 退出码 0；`downgrade -1` → 0；`upgrade head` → 0（**PostGIS 实测 not_run：本机无 docker/PostGIS 服务端，如实披露**；口径＝SQLite 全链 + SQL 逐条审计 + 既有迁移测试，见 DECISIONS D1）
- `.venv/bin/python -m alembic heads` → 恰 1 个（`0118_atlas_v5_workflow_v5`）
- `rg -n "SET [a-z_]+ = [01]" migrations/versions/` → 仅 `0118:82 version = 1`（Integer 列，合法）
- `.venv/bin/python -m pytest tests/test_deploy_migration_wiring.py tests/test_sqlite_fk_noop_contract.py -q --no-cov` → **32 passed，连续两遍**（41.88s / 94.45s）
- `.venv/bin/python -m ruff check app/ tests/ scripts/ main.py manage.py`（ruff==0.16.8 CI 钉版）→ `All checks passed!` 退出码 0
- `pnpm run typecheck` → 0；`pnpm run lint` → 0；`pnpm exec vitest run lib/map-kit/renderer.test.ts --maxWorkers=2` → 45 passed
- `.venv/bin/python -m pytest tests -k yearbook -q --no-cov` → 9 passed, 17 skipped
- `.venv/bin/python -m pytest tests/unit/api_contract/test_schemathesis.py -q --no-cov`（schemathesis==4.35.3 与 CI 实测一致，max_examples=30 CI 口径）→ **6 passed，连续两遍**（35.42s / 25.00s）
- 性能门 CI 等价命令（production.yml:810 的 18 文件 `-m perf --no-cov --timeout=180 --timeout-method=thread -q`）→ 第一遍 **131 passed**（327.51s），`Event loop is closed` **零命中**（修复前 CI 日志有泄漏归因）；60 节点耗时：修复前 CI 单发 571.400ms（离群）→ 本地暖态中位 0.934ms（样本 0.92–1.01ms，天花板 200ms 不变）。第二遍 129 passed + 2 个**未修改文件**（test_perf_harness/test_transport_perf）的负载型偶发——与另一 pytest 进程并行时引入，单独复跑 `2 passed`（7.08s），非回归；修改子集干净第二遍 `pytest tests/benchmarks/{test_planner_runtime_perf,test_job_runtime_perf,test_data_control_plane_v5}.py -m perf …` → **35 passed**（221.81s）
- `.venv/bin/python scripts/refresh_derived_artifacts.py --lock` → PASS×2（refresh + CI 等价复核）；`--check` → 全 fresh，退出码 0（零写入）
- `.venv-mypy/bin/python -m mypy`（CI 钉版集合）→ `Success: no issues found in 41 source files`
- `.venv/bin/python scripts/debt_ratchet.py check` → 退出码 0
- `git diff --check origin/master...HEAD` → 通过

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，86 次工具调用实测，独立于实现者）；结论：**ACCEPT——无未处理 P0/P1**。
- 计数：P0 ×0 / P1 ×0 / P2 ×1（观察项，已有归属）/ P3 ×4（2 项已清偿、2 项接受/归属）
- 逐条清偿：
  - `P3-1 CHANGELOG #2411/#2415 条目非标题逐字` → 两条改为标题逐字引用 + 复验 `--check` fresh / 迁移链 0
  - `P3-2 0118 docstring「无数据回填」低估回填面` → 改为如实列举全部回填列 + 复验 `alembic upgrade head` 0
  - `P3-3 .venv* 不被 .gitignore 覆盖` → 本波物理删除 `.venv-mypy`；`.gitignore` 模式留后续基础设施波（非本波所有权）
  - `P3-4 median-of-5 样本量小于 median-of-50` → 接受（中位数抗 2 个离群、天花板语义未变）
- 未清偿项：无（P2 观察项 ADR-0339 dangling 引用归属 P5 面，已在残余风险 (e) 披露）
- Review 全文：`planning/GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS/REVIEW.md`

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部为 additive/测试面/派生面——0118 仅改一条 UPDATE 的字面量类型（两方言等价）；schemathesis/perf 改动均在测试文件；lock 加性上移一版（fastapi 0.168.0，在 requirements.txt 声明窗口内）；棘轮除一条披露上调外全为下调；CHANGELOG/台账纯追加。
- 回滚开关：无 env 开关需求——单 commit revert 即可回滚全部；派生文件可由 `refresh_derived_artifacts.py` 重生成。
- 残余风险：(a) PostGIS 全新库实测 not_run（无 docker 环境），SQL 审计口径已尽力但不替代实测——CI 的 DB Migration Gate 将在本 PR 上给出最终证据；(b) OpenAPI 面月翻倍趋势（394→863 paths）将使生成成本持续逼近各门禁预算，建议后续波给 `app.openapi()` 加持久缓存或按域裁剪；(c) dict_str_any +46 的实际收敛归属 P3/P4/P5 占用面文件，需后续维护波处理；(d) `c1d2e3f4a5b6:58` 的 `server_default=sa.text('0')`（Boolean 列、SQLite 分支内）为低风险方言耦合隐患，建议顺手改 `sa.false()`；(e) **跨波残留披露**：RELEASE_READINESS 快照再生成后 `integration_preflight` pass→fail——`docs/adr/0339:114` 引用的 `scripts/model_catalog_drift_check.py` 全历史零提交（#2412/P5 引入，master 快照生成于 #2412 合并前故从未暴露）；快照为诚实证据，verdict 本就 NOT-READY；脚本补建或 ADR 修正归属 P5 面后续波。

## Out of Scope

- P2 六分片残余测试与产品面、harness、`docs/quality/SHARD_RED_LIST.md`（P2）——未触碰。
- P3 年鉴/本地制图新功能面（`local_yearbook.py` 仅 `:887`，本波实际零改动）——未触碰。
- P4 atlas/workflow 新功能（atlas_jobs / atlas_batch / workflow_runtime / workflow_templates 等 +29 处 dict_str_any 的收敛）——越界面，披露归属后续。
- P5 Pi 文件与 `app/tools/tool_catalog.py` 投影层（性能审计确认 60 节点退化与其无关）——未触碰；其 ADR 0339 的 `model_catalog_drift_check.py` 缺失残留（见残余风险 (e)）同样不动，归属 P5 面。
- Schemathesis allowlist——零新增（根因是 loader 超时，非端点失败）。

## 附：仓库 secret 提醒（重申）

仓库 secret 无 `LLM_API_KEY`——**real-provider nightly 未 armed**；merge 后 nightly 的 real-provider 车道将继续走 mock/skip 口径，需要人工配置 `LLM_API_KEY` secret 后才可出真实证据。
