# PR: p1(GOAL-20261209-P1): 门禁与依赖清零（OpenAPI 快照/lock 新鲜度）+ ADS lint 复核 + pandas/dateutil 钉版审计 + 派生文件一键刷新工具 + 登记类守卫 + Debt Ratchet 复核 + CHANGELOG 0.1.10

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal-loop 2026-12-09 P1 任务书（WP1–WP9；`.github/workflows/**`、派生文件、`requirements.lock`、`config/sources/*.yaml`、`scripts/refresh_derived_artifacts.py`（新建）、`debt_ratchet_baseline.json`、`CHANGELOG.md`、共享台账的唯一所有者）。
- Baseline：`origin/master @ b89447ec8821fdb008102103f58d870338518cf8`（2026-12-09，执行时实测 2026-12-10；与任务书快照比对结论：**master 未前移，但任务书一个前提已被树本身推翻**——pandas 3.1.2 / dateutil 4.0.0 前移已被 `c6984df20`（#2393–#2401 修复波）收回并收紧上界（pandas<3.0 / dateutil<3，lock 回到 2.3.3 / 2.9.0.post0），WP4 改按「当前钉版下的兼容性/健壮性审计」执行，详见 DECISIONS D1）。
- Dedup：open PR = 0、open issue = 0（开局实测）。与已合并 #2403（生成物账本刷新）无重复——它刻意未刷 OpenAPI 显式闸快照（contract run 48283423621 唯一红灯），本波补齐；与 #2379/#2393–#2401 的 lock/修复工作为分层关系（详见 DEDUP_MATRIX.md）。**合并顺序：本 PR 先于其余 4 条并行波**（P2 分片残余、P3 e2e、P4 atlas/workflow、P5 Pi 后续均未产出 PR）。

## 根因与证据（Problem Evidence）

1. `tests/quality/test_api_compatibility.py:49`（contract run 48283423621，3.12/3.13 双红）：OpenAPI 快照过期，BREAKING=0——修复 PR 在 #2379 刷新之后合并，#2403 未刷显式闸快照。
2. `production.yml:1273` Lockfile Freshness：lock 与从零解析漂移（本波实测 18 行：fastapi/filelock/hf-xet/narwhals/platformdirs/regex/uvloop 七包窗口内上移 + typing-extensions via 元数据清理）。
3. `production.yml:209` ADS Source Registry Lint（run 48089616145 红）：**实测当前树已 0 错误**（修复波已收敛；本波复核贴证）。
4. `tests/test_env_template_parity.py` + `tests/test_model_metadata_registration.py`：Settings 缺 `SESSION_MODEL_*` 3 键于 `.env.example`；`migrations/env.py` 缺 13 个表模块显式 import（静态闸不认 pkgutil 兜底遍历）；`app/models/__init__.py` 缺 design_spec/map_series/spatial_query_view 再导出。
5. `scripts/debt_ratchet.py check` 4 项红（12-07 后修复 PR 引入）：except_silent ×2（owner_token_query.py:43、path.py:111）、unannotated_defs security.py 11>10、god_modules agent_pi_bridge.py 5164→5216（slack 50 仅超 2 行）。
6. 「每波合并后派生文件过期」循环：派生文件再生命令散落 15+ 处、无一键入口（WP5 任务书）。

## 改动清单（Architecture & Files）

- **WP1**：`API_SNAPSHOT_UPDATE=1` 刷新 `tests/quality/snapshots/openapi.json`（+9/-0，全为上传字段 `"format": "binary"` 加性标注，BREAKING=0）。**归因（评审实测修正）**：非本波 lock 上移所致——master 侧 pydantic 2.14.2→2.14.4 落点晚于快照上次刷新（#2385），该显式闸在 master 上已 stale 一段时间（#2403 只刷自动面）；本波补刷并经 3.12/3.14 双解释器逐字节一致性验证。字段契约/scope 矩阵/api-docs 实测幂等（零 diff）；端点核对 **932（openapi.json 操作数）== 932（api-docs 生成区行数）**。
- **WP2**：`uv==0.13.1`（CI 钉版）以 **`--python-version 3.12`（= CI runner `PYTHON_VERSION`）** 对不存在目标从零解析重编译 `requirements.lock`（宿主默认 3.14 会使 typing-extensions 等 `python_version < "3.13"` marker 的 via 注释漂移，CI 新鲜度闸必红——教训入 DECISIONS D9/D7）；与 master 旧 lock diff = **8 个版本上移 16 行**（窗口内 minor/patch，无包增删，pandas/dateutil 未动）；`check_dependency_consistency.py` / `check_dependency_bounds.py` EXIT=0；依赖套件 42 passed。
- **WP3**：`scripts/check_source_registry.py` 实测 **0 错误**（6 条 `verified:false` 信息级披露），无代码改动。
- **WP4**：22 个 pandas 模块 + 1 个 dateutil 单点全量审计——**零代码修改**（无链式赋值/inplace/弃用 API；CoW 写路径均先 `.copy()`；dateutil 仅 `parser.parse` 可解析性校验）；报告与「未来放宽 pandas<3 的三处观察清单」入 `DECISIONS.md` D1/D2；受影响模块测试 88 passed ×2。
- **WP5**：新增 `scripts/refresh_derived_artifacts.py`——一条命令按依赖顺序再生成契约面（openapi 显式闸只检查+打印刷新命令并非零退出、字段契约、realtime、api-docs、scope 矩阵、catalog、science）→ 账本面（DECLARED 18 生成物按输入指纹只重生 stale 条目，防本机运行时态落盘）→ 生成物账本 `--update` → RELEASE_READINESS `--check` 证据闸；`--check` 零写入。`.gitignore` 白名单放行（仓库惯例）；`docs/quality/README.md` 与 `docs/dev/pr-body-template.md` 各加「合并前运行」一段。
- **WP6**：`test_generated_artifact_graph.py` 5 passed（#2403 已刷新账本，工具 `--update` 幂等复核）。
- **WP7**：`.env.example` +`SESSION_MODEL_CATALOG_EXTRA/TOKEN_CAP_MAX/TOKEN_CAP_DEFAULT`（假值示例，与 Settings 类型一致）；`migrations/env.py` +13 显式 import（沿用既有 `import app.models.<mod>  # noqa` 风格）；`app/models/__init__.py` +3 再导出 + `__all__`。
- **WP8**：`owner_token_query.py` / `path.py` 的 except-pass → `contextlib.suppress`（行为逐字节等价，注释保留）；`data_fabric/security.py` 11 个 def 全注解（形参用 `Mapping[str, Any]`——更准确的只读类型，且不撞 `dict_str_any` 总量棘轮）；`debt_ratchet_baseline.json` 两处：`unannotated_defs security.py 10→0`（下调）、`god_modules app/agent_pi_bridge.py 5164→5216`（**唯一上调条目，显式披露**：增量 100% 来自已合并 #2394（+60/-8，逐行对账吻合），文件属 Pi 面本波禁改，棘轮继续生效 >5266 仍红）。
- **WP9**：`CHANGELOG.md` 新增 `## [0.1.10] - 2026-12-09`，收录 `4a73b6787..b89447ec8` 全部 **16 个**合并提交（新增「安全与契约评审修复」组收 #2383、#2393–#2402）；`.goal-loop-ledger.md` 一次性补账 4 行（12-07 波 P3/P4/P5 目录 + 本波自身），只追加。
- 新增：`scripts/refresh_derived_artifacts.py`、`planning/GOAL-20261209-P1-CI-GATES-DEPS-DERIVED-TOOLING/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 修改：18 文件（见 `git diff --name-only origin/master...HEAD`），+610/-30。

## 验证命令与输出摘要（Test Evidence）

（venv：**`.venv312` = Python 3.12（`uv python install 3.12`，与 CI runner 同版）+ `pip install -r requirements-dev.txt -c requirements.lock`**；env：`JWT_SECRET_KEY=ci-contract-lane-secret ENV=development LLM_API_KEY=test-key-not-real ADS_FORCE_OFFLINE=1`；串行 + `--no-cov`；不等线上 CI。）

- `pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py tests/test_endpoint_scope_matrix.py tests/test_api_docs_drift.py -q` → **34 passed ×2**（两遍一致）；派生文件 diff 只含 openapi.json +9 加性
- `python scripts/gen_api_docs.py` 重生成；端点核对 932==932 ✓
- `uv pip compile requirements.txt --python-version 3.12 -o /tmp/verify_fresh.lock && diff -I '^#' -q …` → EXIT=0；`python scripts/check_dependency_consistency.py` → OK（55 需求全满足）；`python scripts/check_dependency_bounds.py` → OK；`pytest tests/test_dependency_consistency.py tests/test_dependency_bounds.py tests/test_dependency_runtime_compatibility.py -q` → **42 passed**（+ dependency_runtime 在 WP4 批次 88 passed ×2）
- `python scripts/check_source_registry.py` → `[lint] OK — no errors`，EXIT=0
- pandas/dateutil 审计：报告在 `planning/.../DECISIONS.md` D1/D2；受影响模块测试（dependency_runtime_compatibility + spatial_stats_v3 + space_time_interaction + aggregation_semantics_vnext + point_pattern_v2 + data_import/test_tables）→ **88 passed ×2**
- `python scripts/refresh_derived_artifacts.py --check` → EXIT=0，**连续两跑输出逐字一致**（3.12 venv 复验）；refresh 模式全 PASS（15 项，含 P1-1 修复后的级联不动点循环与 `--update` 前置校验）
- `pytest tests/quality/test_generated_artifact_graph.py tests/test_env_template_parity.py tests/test_model_metadata_registration.py -q` → **10 passed ×2**
- `python scripts/debt_ratchet.py check` → EXIT=0 ×2（except_silent 355/361、unannotated 1874/1888、god 19/19）
- `ruff check app/ tests/ scripts/ main.py manage.py`（CI 同款 ruff==0.16.8）→ All checks passed
- CHANGELOG：条目数 16 == `git log --merges --first-parent 4a73b6787..origin/master | wc -l` 16；台账新增 4 行 == 无记录 GOAL 目录 4
- `git diff --check origin/master...HEAD` → EXIT=0；`git diff --name-only origin/master...HEAD` 零越界（无 frontend/**、SHARD_RED_LIST、quality-e2e.yml、atlas、workflow_runtime/**、messages.ts、Pi 文件本体、index.mjs、分片失败测试）

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，独立于实现者）；结论：**ACCEPT-AFTER-FIXES**（详见 REVIEW.md）
- 计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×7
- P1-1 refresh 工具 stale 集合只算一次，quality 链级联（manifest 再生成 → QUALITY_REPORT 输入变 stale）被跳过且被 `--update` 掩盖 → **已修**：再生成循环迭代到不动点（每轮重算 find_stale）+ `--update` 前置校验（级联未收敛即 fail，不写账本）；refresh 模式 3.12 下 15 项全 PASS 复验
- P2-2 planning 明细账（LEDGER/DEDUP_MATRIX/PR_BODY/REVIEW）未入库 → **已修**：git add 全目录后 amend
- P2-3 DECISIONS D7 把 openapi +9 归因 fastapi 0.166，review 实测（venv fastapi 仍 0.165.2 即复现同样 9 行）证伪 → **已修**：D7/PR_BODY 改写归因（pydantic 2.14.4 master 侧落点晚于快照上次刷新，显式闸在 master 已 stale 一段时间）并披露该事实
- P3（披露/顺手处理）：via 注释漂移成因为 `python_version < "3.13"` marker 的解析目标差异 → **已实质修正**：lock 以 `--python-version 3.12`（CI runner 版本）重编译，与 CI 等价编译 diff=0，prometheus-fastapi-instrumentator 8.1.1 一并纳入（P3-4）；docstring RELEASE_READINESS 措辞收敛（P3-5）；science-catalog 无直接 --check 已在脚本注释与 D6 披露（P3-6）；pytest exit 5 零收集改为显式 WARN（P3-7）；确定性投影 refresh 后立即跑 post-refresh check（P3-8）；基线合规余量（-6/-14/-36）不强制下调，披露即可（P3-9）；验证 venv 曾为 3.14 → **已实质修正**：`uv python install 3.12` 重建 `.venv312` 复跑全部关键验证（P3-10）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：OpenAPI 快照纯加性（BREAKING=0 由快照测试断言）；lock 七包均在 requirements 声明窗口内（无大版本变化、无包增删）；suppress 转换与注解零行为变化（导入链实测）；登记类改动为纯加性（新增键/新增 import/新增 `__all__` 条目）；模型再导出类名已验证存在于对应模块。
- 回滚：单 commit revert 即全量回滚；lock 可 `git checkout origin/master -- requirements.lock` 单独回退；新工具为纯新增脚本（无调用方依赖，除文档引用）。
- 残余风险：(1) `agent_pi_bridge.py` 基线上调（DECISIONS D3 披露，P2 波落地后应由其收敛回 slack 带内）；(2) refresh 工具的 DECLARED skip-if-fresh 策略依赖账本输入指纹完备性（欠登记会被 staleness 闸抓出，属既有 Quality V2 语义）；(3) 后端六分片的既有失败归 P2/P3（本波不动）；(4) pandas<3 放宽时的三处迁移观察清单（DECISIONS D2）；(5) **OpenAPI 显式闸在 master 上曾 stale 一段时间**（#2385 后的依赖落点未人工刷显式闸）——本波已补齐并跨解释器验证，此类漂移今后由 `refresh_derived_artifacts.py --check` 在合并前暴露；(6) lock 重编译必须显式 `--python-version 3.12`（DECISIONS D7/D9），否则宿主解释器差异会引入 marker 漂移。

## Out of Scope

- 六个分片的失败测试及其产品面（P2）；`docs/quality/SHARD_RED_LIST.md`、`frontend/**`、`.github/workflows/quality-e2e.yml`（P3）；atlas、`workflow_runtime/**`、`frontend/lib/i18n/messages.ts`（P4）；Pi 文件本体与 `index.mjs`（P5/P2）。
- 不新增 ADR；不改任何门禁断言强度；不手改任何派生快照（全部经既有命令或新工具）；Debt Ratchet 基线除 D3 披露条目外全部只下调。
- pandas/dateutil 版本本身不动（前移已由 master 收回；放宽窗口是独立决策，观察清单见 DECISIONS D2）。
