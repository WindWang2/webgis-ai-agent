# PR: p2(GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO): 六分片终验归零——分片 4 稳定核 24 例 + 分片 1/3 残余 + 分片 2 首测 + 分片 5 golden 漂移 + 派生物 staleness + harness 顺序独立性 + 红灯清单重写

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO 任务书（P2 基础完善波：在
  #2414 / #2415 之后的头部对六个后端分片做终验——每分片 CI 命令本地两遍 +
  逆序一遍，逐例分诊清零「纯净基线同集既有红」，重写 `docs/quality/SHARD_RED_LIST.md`）。
- Baseline：`origin/master @ 55aff956c`（2026-12-12，含 #2410–#2415）；收尾复核
  origin/master 未前移（12-13 12:10 实测仍为 `55aff956c`，rebase 为空操作）。
- Dedup：并行波 PR #2416（P1）/ #2418（P3）/ #2419（P4）/ #2420（P5）/
  #2421（agent 代码执行）均 OPEN。文件重叠仅两类：① 各波都会再生成的质量派生物
  （`QUALITY_MANIFEST.md`、`quality-manifest.json`、`quality-report.json`、
  `generated-artifacts.json`；#2421 另有 `QUALITY_REPORT.md` 与 execution-catalog）
  ——后合入者重跑一次 quality 链 + 账本 `--update`；② #2420 也改
  `app/services/chat/portable_session.py`（本波只加一行行内标记 + 注释，见下）。
  其余 60+ 文件零重叠。逐文件核对见 `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/DEDUP_MATRIX.md`。
- 本分支的 PR 原已存在（#2417，12-12 23:41 由分支上的快照提交 `8dfa2f8df` 开出）；
  本 PR 为同一分支的完整交付，标题/正文已更新。

## 根因与证据（Problem Evidence）

**六分片基线表 → 终验表**（基线 = `55aff956c` 纯净树两遍；终验 = `{{FINAL_SHA}}`
干净检出，每分片两遍正向 + 一遍逆序）：

| 分片 | 模块 | 基线 pass1 | 基线 pass2 | 终验 pass1 | 终验 pass2 | 终验逆序 | 顺序独立性 |
|---|---|---|---|---|---|---|---|
{{FINAL_TABLE}}

1. 基线去重失败 42 例（稳定核 39 + 只在其中一遍出现的顺序型 3）。稳定核逐例同集的
   证据：`/tmp/p2zero/baseline/*.xml` 两遍 `comm` 比对；分诊见 DECISIONS D1–D24。
2. **两处真实产品回归**（此前无任何测试经 dispatch 面覆盖）：
   - `app/tools/context_revalidation_tools.py`：`0122fd956` 的 scope 加固后，
     `webgis_context_bind_mission` / `webgis_context_revalidate` 从未把服务端绑定的
     调用方 project 传给服务 → 对所有 project 域 mission 永久 `scope_mismatch`。
   - `app/tools/local_stats.py`：#2410 `3fc7a342b` 把新工具的「decorator + def」
     整段插进 `get_township_center` 的 `@tool(...)` 与其 `def` 之间；`@tool` 原样
     返回函数、装饰器自下而上套用 → `get_township_center` 名字注册到分级图函数，
     真函数成死代码；新工具又未进 `local_data_query` 平台候选表
     （`binding_unbacked` 255）。
3. **补 dispatch 测试时又暴露 5 处工具面缺陷**（27 个「零测试引用」工具的债底下）：
   - `ts_smooth_gapfill`：ADR-0325 严格注解（`9518b0fbe`）把 `values` 收成
     `List[float]`，JSON 表达不了 NaN → 文档承诺的「null 视为缺口」在 dispatch 面不可达。
   - `webgis_diagram_symbol_{inspect,plan,apply}`：函数签名是单个 `args: XxxArgs`
     形参，而 registry 把参数模型字段展开成关键字调用 → 自 `2d51d663d` 起三件全死。
   - `DiagramSymbolApplyArgs.expected_revision: int = Field(None)`：省略即校验失败。
   - `webgis_symbol_layer_{preview,apply,unbind}`：typed 错误被 `_bound_receipt`
     投影掉，调用方只拿到裸 `success=False`。
   - `webgis_print_layout_preview`：`PreviewArgs.plan` 进了参数模型、函数从未收
     这个字段 → 每次调用参数不匹配，工具面不可达。
4. **harness 顺序泄漏**：`CancellationRegistry` 进程全局按 `job_id` 索引，而多数
   测试各用全新 sqlite 库（自增 id 从 1 重来）。先序测试留下的已取消令牌让后序
   同号 job 在派发前被判取消——基线里分片 2 `test_delivery_loop_real_services` 与
   分片 3 `test_malicious_names…` 两例「只在其中一遍红」的共同根因（纯净树确定性
   复现 2/2；探针：修前 544 条残留 / 386 条含已取消令牌）。
   - **同族第二处**（终验第一遍才显形）：`test_api_g31::test_review2_session_only_tool_journey`
     在同步测试体里绑定 `ToolExecutionContext` 不复位，contextvar 写入落在 pytest
     主线程活动上下文上并被后续测试继承 → `execute_execution_plan` 的会话隔离门
     （#1708）读到别人的 session 而 fail-closed 误拒（`test_partition_entries` ×2）。
     基线清单下二者分属不同分片故不显形；新增 6 个测试模块使轮转清单位移后同
     worker 相邻即触发（纯净树确定性复现 2/2）。
5. **派生物**：`scripts/model_catalog_drift_check.py` 被 ADR-0339 与工作流引用，但
   `.gitignore` 的 `/scripts/*` 把它吞掉从未入库（#2412 合并缺陷；本地有文件时
   preflight 照样绿）；workflow-catalog 指纹漂移；quality 清单陈旧。

## 改动清单（Architecture & Files）

**逐文件修复表**（相对 origin/master 共 70 个文件；分类见红灯清单 §二）：

| 面 | 文件 | 改动 |
|---|---|---|
| 产品回归 | `app/tools/context_revalidation_tools.py` | 新增 `_caller_project_id()`（`best_effort`；`ToolExecutionContext.project_id` → `RuntimeContext.project_id` → `""`），两处服务调用透传 |
| 产品回归 | `app/tools/local_stats.py`、`app/lib/gis/algorithms/platform.py` | 装饰器块归位；平台候选表补登记 |
| 工具面缺陷 | `app/tools/strict_schema_types.py`、`science_temporal_tools.py` | 新增 `NullableNumListArg`；`ts_smooth_gapfill.values` 恢复缺口入口 |
| 工具面缺陷 | `app/tools/diagram_symbol_tools.py` | 签名逐字对齐参数模型；`expected_revision: Optional[int]` |
| 工具面缺陷 | `app/tools/cartographic_asset_tools.py` | `_bound_receipt` 失败路径透传 `code/message/correction_hint` |
| 工具面缺陷 | `app/tools/print_layout_tools.py` | `plan` 形参 → `service.preview(plan_override=…)`（与 REST 同契约） |
| 他波合并缺陷 | `migrations/env.py`、`app/services/chat/sse_contracts.py`、`.github/workflows/model-catalog-refresh.yml` | 两行模型 import；词表登记 3 个事件类型；`concurrency.group` |
| 描述符/变体 | `app/tools/{acceptance,session_model,turn_context,feature_proposal}_tools.py`、`app/lib/gis/algorithms/{data_access,network,terrain}.py` | `tags` ×11、`side_effect` ×2（见 Review 节的风险说明）；4 个重算法按实现活守卫声明规模窗口 |
| harness | `tests/conftest.py`、`tests/topology_workbench/test_api_g31.py`、`tests/data_operations/test_scale.py` | 两个 autouse 复位夹具（取消令牌表 / 工具执行上下文）；泄漏源测试加复位器；RSS 量具改真实增量（阈值 1200 不动） |
| 派生物 | `scripts/model_catalog_drift_check.py`（新增）、`.gitignore`、`docs/quality/*`、`docs/catalog/execution-catalog/*`、`docs/workflows/workflow-catalog.md`、`docs/science/BENCHMARK_MANIFEST.md` | 脚本入库 + 白名单一行；全部再生成（quality 链 4 轮级联 + 账本 `--update`） |
| 棘轮 | `docs/quality/findings-baseline.json` | 上限下调（见验证节） |
| 门与文档 | `scripts/check_import_boundaries.py`、`docs/architecture.md`、`docs/quality/SHARD_RED_LIST.md`、12-06 波 PR_BODY | h01 错误信息/文档引用同步登记表；红灯清单重写；一处 file-URL 字面量改述 |
| 测试 | 20 个既有测试文件（改钉现行契约）+ 7 个新测试文件 | 见「回归」 |

- 关键契约：registry 的调用形状 = 「`args_model` 校验后把**全部字段**（含缺省值）
  展开成关键字调用工具函数」——工具函数签名必须逐字对齐参数模型字段（D19 的
  3 处缺陷都源于此）。
- 新增测试：`tests/unit/tools/test_{session_runtime,science,dataset_authoring,cartography}_tools_dispatch.py`
  （22 / 17 / 21 / 28 例）、`tests/unit/gis/test_event_table_artifact_contract.py`（7）、
  `tests/unit/test_model_catalog_drift_check.py`（10）、`tests/test_tool_registry.py`
  （AST 守卫 2 例）、`tests/test_context_revalidation_tools.py`（透传守卫 1 例）。

## 跨波同步请求（可 revert 单 hunk）

- **P5** `app/services/chat/portable_session.py`：惰性 import 行尾一行 `# h01:allow`
  标记 + 上方一段注释（零行为）。ADR-0216 h01 零容忍门（含函数级懒导入）与 doctor
  探针的路由表 introspection 冲突；用的是门契约自带的逃生口，且
  `tests/test_import_boundaries.py` 同步为「恰好登记过的 1 处 + 计数钉死」并保留
  负向 fixture。若 P5 不认可，可 revert 该注释 hunk（回滚后该例回红）。
- **P5** `scripts/model_catalog_drift_check.py`：按 ADR-0339 WP6 与工作流调用面落的
  实现，请 owner 复核与原意一致。
- **P3（年鉴/本地制图）** `app/tools/local_stats.py` + `platform.py`：#2410 回归的
  最小修复（装饰器归位 + 一条候选登记），未触碰 `app/services/local_yearbook.py`。
- **P4** `migrations/env.py`：#2413 新模型模块漏接显式清单，补两行。
- **已合并的 12-06 波**（`GOAL-20261205-P2-FRONTEND-CARTOGRAPHY-CI-ENV-GATES`）
  `PR_BODY.md` 一处：历史文档里记录的 grep 命令含三斜杠 file-URL 字面量，触发
  `test_planning_markdown_has_no_absolute_file_links`（该门对 `planning/**` 整体
  fail-closed）。处置为就地改述并注明（证据内容「命令意图 + 0 命中」保留），
  **没有**为历史文档给门开豁免。该波已合并、非 open PR；独立 review 复核认定
  「保留 + 披露」优于豁免。

## 验证命令与输出摘要（Test Evidence）

- 命令（每分片，`@/tmp/p2zero/final-targets-sh{N}.txt` 为 HEAD 清单）：
  `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE --junitxml=… @targets`
  → 六分片三遍结果见上表；逐遍日志 `/tmp/p2zero/final/`。
- `python scripts/check_shard_order_independence.py --compare-only --xml-a sh{N}-pass1.xml --xml-b sh{N}-rev.xml --expected-modules <模块数>` → {{ADJUDICATOR}}
- `pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q` → {{AUTH_BOUNDARY}}（鉴权与边界零弱化）
- `ruff check app/ tests/ main.py manage.py` → `All checks passed!`（exit 0）
- `git diff --check origin/master...HEAD` → 无输出（exit 0）
- `git diff --name-only origin/master...HEAD | grep -E "<P1 所有权文件>"` → 无匹配
  （0118 迁移、`local_yearbook.py`、`renderer.test.ts`、Schemathesis、性能基准测试、
  `requirements.lock`、Mypy / Debt 基线、`CHANGELOG.md`、`.goal-loop-ledger.md` 均未触碰）
- `python scripts/check_integration_preflight.py` → PASS（6/6：ownership_structure /
  ownership_artifact_parity / migration_heads / adr_watermark / generated_staleness /
  generated_hand_edits）
- 派生类闸门：`test_quality_manifest_gate` + `test_generated_artifact_graph` +
  `test_findings_ratchet_gate` + `test_quality_v3_{release,coordination}` +
  `test_workflow_guards` + docs/governance/oracle 等 → 316 passed
- `python scripts/debt_ratchet.py check` → **FAILED**：`dict_str_any: 9530 > baseline 9484 (+46)`
  （基线即为 9530；本波零新增 `dict[str, Any]`；+46 在 P4/P5/#2410 文件，基线归 P1，
  #2416 正在重钉 —— 本波边界内不可清偿，如实保留）
- **棘轮前后值**（只降不升）：`binding_unbacked` 255 → **254**（上限 254 未动）；
  tier-1 工具 33（上限 40 未动）；`metadata_incomplete` 152 / `result_size_unknown` 39
  （上限 158 / 76 未动）；findings `TOOL_UNTESTED` 27 → **0**（基线 8 → **0**）、
  `TOOL_DESCRIPTOR_INCOMPLETE` 11 → **0**、`ALGO_HEAVY_NO_VARIANTS` 4 → **0**
  （基线 1 → **0**）、`ARTIFACT_TYPE_UNTESTED` 1 → **0**；行为化 dispatch 覆盖
  320 → **347**（下限 163 → **347**）。
- 派生物 diff 可归因（`quality-manifest.json` 解析对比）：findings 43 → 0；
  工具/算法/能力 686 / 274 / 237 零增删；变化的字段仅 27 个工具的 behavior/flags、
  11 个 tags、2 个 side_effect、4 个算法的 backend_variants，以及基线本身陈旧的测试引用。
- 回归：新增 7 个测试文件各两遍一致（见上）；相邻面 488 passed（引用了被改工具/算法
  的 20 个既有文件）+ lexicon/surface/ABI/conformance 369 passed。
- 纪律：本地 `-n 2`、`--no-cov`、`-m "not perf and not cartography and not real_services"`；
  基线与终验均在脱离会话的驱动下串行（一次只跑一个分片）；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：只读 subagent（独立于实现者，不改文件、不跑重负载）；两轮。
- 结论：第一轮（`96e2b4aba`）**ACCEPT-AFTER-FIXES** → 第二轮（清偿增量）**ACCEPT**。
- 计数：第一轮 P0 ×0 / P1 ×0 / P2 ×1 / P3 ×6；第二轮 P0 ×0 / P1 ×0 / P2 ×0 /
  P3 ×2（均为 PR 正文文字，已回填）。**未清偿的 P0 / P1：无。**
- 逐条清偿：
  - `P2-1 「42 例全部修复」言过其实（debt_ratchet 留红）` → 提交说明与本正文改为
    「41/42 清偿 + 1 例 P1 所有权残余」并写明合并顺序依赖。
  - `P3-1 terrain.py 注释声称的等式不成立` → 注释更正（硬顶只在实现常量上）。
  - `P3-2 expected_revision 注释机理不准` → 改为 schema 层面的准确表述。
  - `P3-3 改写他波历史文档以过文档门` → 保留 + 显眼披露（见跨波节）。
  - `P3-4 test_skill_api 夹具污染全局库` → 只删自己建的行。
  - `P3-5 gpu 派发断言调整` → 认定合理，无动作。
  - `P3-6 findings-baseline note4 少列一处` → 补齐。
  - 第二轮对执行上下文泄漏修复做了探针实证（pytest-asyncio 1.5.0 / auto 模式下
    同步夹具复位先于任务上下文拷贝；无合法夹具用法被破坏）。
- 未清偿项：无 P0 / P1。全文见 `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 API/DB schema 变更；`migrations/env.py` 只补 import。工具参数模型变化
  三处——`ts_smooth_gapfill.values` 元素放宽为可空（原先被拒的 `null` 现在被接受并
  填补，schema 节点 `items.type` 由 `"number"` 变 `["number","null"]`，strict 卫生
  谓词仍 clean）；`webgis_diagram_symbol_apply.expected_revision` 可省略；
  `webgis_print_layout_preview` 新增可选 `plan`。均为「让文档承诺的入口可达」。
- 两个 `side_effect` 补全：`webgis_map_acceptance_inspect` → `pure`（inspect / preview /
  diff 三模式经服务层核实为零写路径；因此对 no-mutation 子代理可见、可自动重放 ——
  tier 与会话所有权不变，`session_id` 仍由 dispatcher 注入）；
  `webgis_map_remediation_plan` → `state_mutation`（plan 模式把提案持久化进会话数据，
  ≤4 FIFO；对只读子代理面仍不可见）。
- 回滚方式：revert 单 commit（{{FINAL_SHA}}）。拆分回滚：h01 标记 / 各产品修复 /
  conftest 复位均为独立 hunk；但回滚派生物再生成会同时回退红灯清单。
- 残余风险：{{RESIDUAL_RISK}}

## Out of Scope

- 不合并 PR，不等线上 CI。
- debt ratchet +46（P1 所有权，#2416）；lockfile freshness 与 Mypy allowlist 棘轮
  未复核（P1 所有，本波未触碰 `requirements.lock` 与 allowlist）。
- P3 年鉴/本地制图、P4 atlas/workflow、P5 Pi 的新功能；他域 golden 语料
  （`test_golden_surface_quality_gate` 本基线不复现，未改）。
- 不新增 ADR；不改共享 `.goal-loop-ledger.md`。
