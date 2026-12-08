# PR: p1(GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES): CI 门禁与派生文件清零（OpenAPI/api-docs/契约重生成）+ Debt Ratchet 新增债务清零与五类再收敛 + lock 新鲜度/filelock CVE + 性能门审定级残余 + GIS_MANIFEST_STRICT 移除 + real-provider nightly 接线 + CHANGELOG 0.1.9

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES`（2026-12-07 P1 波，基线完善方向）。前置：12-06 波五目标（#2365–#2369）+ 8 个 dependabot（#2370–#2377）+ 热修 #2378 已全部合入基线。
- Baseline：`origin/master @ 4a73b6787`（2026-12-07，执行时实测无前移；与任务书快照一致）。
- Dedup：open PR=0（开局 gh 实测）。并行兄弟波次 P2/P3/P4/P5 各自持有占用面；本 PR 全程零触碰 P2 硬禁区（data_fabric/六分片残余测试/SHARD_RED_LIST）、P3（frontend/atlas/quality-e2e.yml），对 P4/P5 仅任务书明文允许的注解/类型/except 收窄。**合并顺序：本 PR 先于其余 4 条并行 PR**（其余波次以本 PR 的债务新基线与刷新快照为起点）。明细：`planning/GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES/DEDUP_MATRIX.md`。

## 根因与证据（Problem Evidence）

1. **contract 工作流「OpenAPI snapshot」红**（run 47830187089 / 47839297511）：`tests/quality/test_api_compatibility.py:49` 快照过期——12-07 合并 12-06 波时 `docs/api-docs.md` 手工取并集、快照未显式刷新（additive 变化也需刷新的字节闸）。
2. **Debt Ratchet Gate 红**（run 47830187201）：12-06 波在 P1 重锚之后合并的 PR 新增 except_silent +2、unannotated_defs +17、unannotated_defs_pct 8.58>8.55、dict_str_any +51（workflow_hooks/workflow_schedules/schedules/webhooks/usage_ledger/data_fabric）。
3. **Lockfile Freshness 红**：dependabot #2374–#2377 改 requirements.txt 约束（pandas<4.0 / sqlalchemy<2.2 / dateutil<5 / pyarrow≥26.0.1）后 lock 未按新鲜度口径重编译；Dependency CVE Audit：filelock 4.2.8 命中 6 条 CVE（修复版 4.3.0）。
4. **Performance Regression Gate 残余**：`QS-hotspot-significance-geometry_line` fallback tier expected degraded, got minimal（SHARD_RED_LIST §二.C 审定级：需按触发条件求值 getis 已声明回退 fb→visual_density，武断实现翻转 20+ 冻结行）。
5. **GIS_MANIFEST_STRICT 逃生开关仍在**：`runtime_manifest.py:782-787` 降级分支 + `main.py:421` 逃生注释 + docs 5 处文案；manifest fatal 已为 0 且 CI 有守门 job（12-03 P1 D7 记「移除留后续决策」）。
6. **real-provider 旅程未接线**：`tests/integration/test_continuation_real_provider.py`（12-03 P6 引入）无任何 lane 运行它。
7. **CHANGELOG 缺 [0.1.9]**（最新 [0.1.8]）；共享台账缺 12-06 五波等 19 个 GOAL 目录记录。

## 改动清单（Architecture & Files）

- **WP1 派生文件**：`tests/quality/snapshots/openapi.json` API_SNAPSHOT_UPDATE=1 刷新（**+178/−0 纯加性**；语义新增 55 项 = 12-06 波既有 atlas 端点 ×2 的 schema 族 + WP4 重锁后 fastapi 0.162→0.165.2 再生成带入的 9 处既有 multipart schema `format: binary` 标注细化——快照反映当前锁环境是字节闸的本意；BREAKING=0；numstat 实证）；字段契约 refresh（无 drift）；`docs/dev/endpoint-scope-matrix.csv` +2 行（两新端点）。
- **WP2 api-docs 真重生成**：`JWT_SECRET_KEY=… ENV=development python scripts/gen_api_docs.py` 原地重生成 `docs/api-docs.md`（替换手工并集）：diff = +2 端点行 + 总数行 926→928，`openapi operations 实测 = 928`（核对命令见验证节），drift 3 passed。
- **WP3 债务清零与再收敛**（全部为真实代码动作，行为零变化）：
  - 新增债务逐项：P4/P5 的 +17 注解（workflow_hooks ×5、workflow_schedules ×9、usage_ledger ×5、schedules/webhooks `__init__ -> None` ×2）；schedules.py L580 静默 except **收窄为 `SQLAlchemyError`**（任务书 WP3 明文指定动作；try 体异常面全部为 SQLAlchemy 异常族，收窄理由已在代码注释成文）+ debug 日志。
  - 再收敛：Tier-A 路由注解 282 处（镜像 decorator `response_model` 实参 → FastAPI 显式 response_model 优先，OpenAPI 零变化，快照纯加性为证）；dict[str, Any]→dict[str, object] 52 文件 1257 处（排除 schemas/pydantic/APIRouter/全部禁区树）；except_silent 82 处补 debug 日志（**异常类型一律未动**；12-06 波 61 处先例同款文案——L580 这 1 处收窄是上文任务书指定项，不计入此批量口径）；assertless_tests 10 处补真实断言（4 处实质值断言 + 5 处返回契约钉——逐一核实函数签名后写 `is None`/`==[]`，1 处计数器口径修正 np.testing→pytest.raises；无 assert True 凑数）。
  - 基线下调（`scripts/debt_ratchet_baseline.json` 重生成）＋逐类前后表见下。
- **WP4**：`requirements.lock` 以 uv==0.13.1（CI 同版）从零重编译——freshness 等价命令 exit 0；filelock 4.2.8→4.3.3（纯解析器输出，无手工钉版）；requirements.txt 未改。
- **WP5**：`app/services/gis_harness/fallback_v3.py` 新增 optional 参数 `declared_degraded_disclosure`（默认空串=既有调用方不变）+ `app/services/gis_harness/workflow_compiler.py` 阶段 14 四条触发门（无可执行角色 + 无阻断 + 任务原生 workflow + degraded 级近似回退且目标生产能力在计划内；白名单 visual_density→kde_density/hotspot/grid_binning）。720 条参考场景恰好只翻转目标 1 行。
- **WP6**：`app/lib/gis/runtime_manifest.py` fatal 一律 `RuntimeError`（逃生分支删除）、`app/main.py` 注释更新、docs 4 处文案同步（architecture / PI_UPSTREAM_COMPAT_MATRIX / adr-0079 / capability-abi-v2-design）；`rg -n "GIS_MANIFEST_STRICT" app/ tests/ docs/` = 0。
- **WP7**：`production.yml` nightly-matrix 新增 secret-gated 步骤（`PI_REAL_PROVIDER_JOURNEY=1` + `LLM_API_KEY: ${{ secrets.LLM_API_KEY }}`；armed 时 submodule init + vendor 构建；`asgi-lifespan` 为 job 安装行 lane 级测试 extras；无 secret/未构建时测试自身 skip，作业摘要写 not_run 与跳过原因）。
- **WP8**：`CHANGELOG.md` 新增 `## [0.1.9] - 2026-12-07`（14 条合并，与 `git log --merges --first-parent c8b93d7b4..origin/master | wc -l` = 14 一致；dependabot+热修归「依赖与维护」组）。
- **WP9**：`.goal-loop-ledger.md` 追加补账节（19 行 = 19 个无记录 GOAL 目录；diff 仅追加；PR 号见本节——本 PR 创建后以第二提交追加）。
- 新增：`planning/GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`。
- 修改：130 文件（+2085/−1700，staged numstat）。

**债务逐类前后表（`debt_ratchet.py measure` 实测；×0.9 上限=12-06 重锚值×0.9）**

| 类别 | 12-06 重锚值 | ×0.9 上限 | 收敛后（新基线） | 收敛率 | 状态 |
|---|---|---|---|---|---|
| except_silent | 442 | 397.8 | **361** | −18.3% | OK |
| unannotated_defs | 2184 | 1965.6 | **1898** | −13.1% | OK |
| unannotated_defs_pct | 8.55 | 7.695 | **7.4** | −13.5% | OK |
| dict_str_any | 10769 | 9692.1 | **9564** | −11.2% | OK |
| assertless_tests | 68 | 61.2 | **58** | −14.7% | OK |
| frontend_explicit_any | 383 | — | 383 | — | KEEP（P3 占 frontend/** 全禁，任务书无豁免条款，见 DECISIONS D2） |
| god_modules | 19 / 55630 行 | — | 19 / 55630 | — | KEEP（10% LOC=5563 行拆分超单波范围，12-06 REVIEW P2-2 已披露留后续） |

非豁免 per-file 回归 = **0**（程序化逐条对比新旧基线）。唯一豁免条目：`app/services/data_fabric/adapters/geoparquet_adapter.py` except_silent 5→6（P2 占用面，任务书明文除外）。

**hotspot 回退设计说明（WP5）**：四条触发门 + 白名单的设计依据、720 行爆炸半径仿真（恰好 1 行）、与 spatial-regression 的分界语义、113 条冻结行清单——详见 `planning/.../DECISIONS.md` D1。

## 验证命令与输出摘要（Test Evidence）

```
API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py → 14 passed, 1 skipped（刷新后）
pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py \
  tests/test_endpoint_scope_matrix.py tests/test_api_docs_drift.py -q → 29 passed（验收四联）
pytest tests/quality/...（同上七文件含 dependency_consistency/capability_binding/xfail_ledger）
  连续两遍 → 54 passed × 2
pytest tests/unit/api_contract -q --ignore=test_schemathesis.py → 62 passed
python scripts/generate_endpoint_scope_matrix.py → wrote（+2 行）
python scripts/gen_api_docs.py（env JWT_SECRET_KEY/ENV）→ refreshed；端点总数核对：
  openapi operations=928 == api-docs「_端点总数：928」
python scripts/debt_ratchet.py check → exit 0（361/1898/7.4/9564/58 全部 = 新基线）
uv pip compile requirements.txt -o /tmp/fresh && diff -I '^#' -q requirements.lock /tmp/fresh → exit 0
pip-audit -r requirements.lock → No known vulnerabilities found（filelock 0 CVE）
pytest tests/test_dependency_consistency.py -q → 5 passed
pytest（性能门等价命令，production.yml:810 十八文件 -m perf）→ 131 passed（第一遍）；
  第二遍见下（关键 Oracle 连续两遍）
pytest tests/unit/gis/test_capability_binding_conformance.py tests/test_xfail_ledger.py -q → 20 passed
pytest "test_quality_scenario_corpus::test_slice_geometry_states_green[science_]"（+basemap_+data_）→ 3 passed
rg -n "GIS_MANIFEST_STRICT" app/ tests/ docs/ → 0 命中
python -c "import yaml; yaml.safe_load(open('.github/workflows/production.yml'))" → OK
ruff check app/ tests/ scripts/ main.py manage.py → exit 0
git diff --check → 干净
```

- 回归（受影响面分批，全绿）：workflow+usage 79、断言面 235、geo+session 113、路由+executor 121、collab+mapspec+network 192、engine 相邻 346。**基线既有失败披露**：本地另有 10 处失败（project_data_refresh ×6、geocompute authz/execution 等）——stash A/B 于干净 master 同口径复现同错，属 SHARD_RED_LIST §二.A 本地环境面（P2 波清单），非本 PR 回归。
- 纪律：本地串行/并行度 ≤2；`--no-cov`；不等线上 CI；关键 Oracle（性能门、验收子集、debt check）两遍。
- 关键 Oracle 验证连续两遍一致：性能门 131 passed ×2；验收七文件 54 passed ×2。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：OpenAPI 纯加性（快照 +178/−0）；response_model 路由注解镜像 → schema 零变化；dict[str, object] 替换全部在非 pydantic/非 router 文件（运行时 typing 擦除，零行为）；lock 前移是扩窗后的最大版解析，`test_dependency_consistency` + freshness 同 gate 互锁。
- 回滚开关：无新增 flag。回滚方式 = revert 本 PR 单 merge commit（派生文件/基线/代码同 revert 即回到 4a73b6787 状态）；WP7 的 nightly 步骤天然 secret-gated（无 secret 即 not_run，不影响任何 PR lane）。
- 残余风险与显式豁免：(1) lock 大版本前移（pandas 2.3.3→3.1.2、dateutil 4.0.0）的运行时兼容面以 `test_dependency_consistency` + 本地回归批验证，六分片全量以线上 CI 为准（不等 CI 纪律）；(2) god_modules 与 frontend_any 未收敛（D2 披露）；(3) **显式豁免条目**：`app/services/session_redis_shared.py` +1 行模块级初始化（修复 12-06 P1 god 拆分遗漏导致的确定性 NameError——`_get_ref_fetch_flight` 的 `global` 绑定本模块命名空间而初始化行留在旧模块；stash A/B 证明干净 master 同错；该文件不在任何并行波占用面，1 行行为恢复式修复）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent（独立上下文，95 次工具调用实测复验）；结论：**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×0 / P2 ×3 / P3 ×8），全文见 `planning/.../REVIEW.md`。
- 逐条清偿：`P2-1 schedules.py L580 收窄与「异常类型未动」表述矛盾 → 保留收窄（任务书 WP3 明文指定动作）+ 代码注释成文收窄理由 + PR body 拆分两口径（82 处批量不动类型 / 1 处指定收窄）`；`P2-2 planning 工件暂存不完整 → 终版 LEDGER/DECISIONS/DEDUP/REVIEW/PR_BODY 全部入库`；`P2-3 越面修复未在 PR 级披露 → 上移至「显式豁免条目」`。P3 ×8（快照口径表述、lock 头部命令行痕迹、工具版本取证、弱断言刻画等）逐条在 REVIEW.md 处置，无代码回退项。

## Out of Scope

- `app/services/data_fabric/**`、六个分片残余失败、`docs/quality/SHARD_RED_LIST.md` 更新（P2——§二.C 由 P2 收口，本 PR body 报明已清偿）。
- `frontend/**`、atlas、quality-e2e.yml（P3）；`workflow_runtime/**`/`workflow_*` 路由行为、`migrations/**`（P4，仅注解/收窄）；`model_runtime/**`/`pi_*`/`app/tools/**` 行为（P5，仅注解）。
- god_modules 拆分（后续波次）；frontend_explicit_any 收敛（P3 占用期不碰）；schemathesis 契约测试（本地无网络 face，线上 CI 覆盖）。
