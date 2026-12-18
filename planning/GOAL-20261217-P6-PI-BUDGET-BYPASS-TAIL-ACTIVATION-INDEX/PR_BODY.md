# PR: feat(p6): Pi 预算护栏旁路补齐 + 密集面尾部工具按需激活 + 决策日志索引化 + 分叉合并失败分型 + 探测指标隔离 + 哨兵复跑（ADR-0351）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P6 goal 任务书「最新 Pi 结合：预算护栏旁路补齐（参数描述）、密集面尾部工具按需激活、决策日志索引化、分叉合并的产物失败分型、探测流量与生产指标隔离、哨兵复跑」；前置为 12-15 P5 / #2459 / ADR-0347 披露的 P3-17、P3-18、P3-20 与密集面尾部残余。
- Baseline：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-16，执行时实测；2026-12-17 收尾重新 fetch 仍未前移）。vendor pin 保持 `867444aa6` / `v1.8.0`，protocol floor 保持 `v1.5.1`。
- Dedup：open PR 只有 #2463（P1 CI triage）与 #2462（QA OpenAPI scenes）。#2462 虽接触 `app/services/tool_catalog.py`，但只追加 weather/biodiversity domain keywords，与本 PR 的激活/预算逻辑 hunk 不同；#2463 已同样记录 python_exec DTZ001 基线红。无 open issue。ADR-0351 未被占用。

## 根因与证据（Problem Evidence）

1. **参数描述是预算护栏旁路**：12-15 P5 的说明长度护栏只约束 tool description；`spawn_subagent.role` 742 chars、`webgis_thematic_style_preview.plan` / `webgis_thematic_style_apply.plan` 各 442 chars、`webgis_map_intent.task_hint` 427 chars、两个 query-view `definition` 各 416 chars 都不受控。新护栏实现位于 `app/services/chat/pi_surface_budget_report.py:299-375`，CLI 接线位于 `scripts/pi_tool_description_budget.py`。
2. **密集面尾部候选被 reserve 永久挤出首轮**：`app/services/tool_catalog.py:444-464` 的 reserve 裁界保留了动态面余量，但密集域尾部 1–2 件 tier-2 无法因当前需求进入首轮；裸 fresh/sticky continuity 又会确定性吃光 reserve，因此激活信号必须是强当期需求。
3. **决策日志读取是全量线性扫描**：fork-merge 与 portable export 只需要单 session/round 投影，却扫描解析整份 JSONL；新只读派生索引位于 `app/services/chat/decision_log_index.py:234-471`，源写入格式不变。
4. **fork-merge 产物失败混入决策条目失败**：血缘端点缺失、target 登记冲突、重复血缘边此前没有封闭原因码；新分型位于 `app/services/artifact_registry.py:52-54,688-816`，merge report 位于 `app/services/chat/session_fork.py:1280-1296`。
5. **探测流量污染生产 last-wins**：`record_surface_projection` 此前只看 surface projection，不区分 `pi-doctor` / `budget-cli` 等探测身份；隔离实现位于 `app/services/chat/pi_surface_metrics.py:207-238`，doctor 输出位于 `scripts/pi_doctor.py:733-741`。

## 改动清单（Architecture & Files）

- **WP1 参数描述护栏**：按参数个数分级上限（≤5 params 240 chars、6–10 params 200 chars、>10 params 160 chars），依据成文于 ADR-0351；超限提示逐项给出 tool / param / 超出字符数。生产注册面当前超限为 0，压缩不改参数语义。
- **WP2 尾部工具按需激活**：尾部候选只有在 declared-domain hit 或 query token 精确命中工具名时才重试消耗 reserve；裸 fresh keyword、sticky/surface continuity、工具描述中的泛用英文词不触发。激活仍按原贪心序与硬预算装入；装不下在 `on_demand_activation.not_activated` 逐项披露 `missing_chars / required_bytes / budget_chars`。
- **WP3 决策日志只读索引**：新增可删除重建的 `tool_decisions.index.sqlite`，按 `(session_id, round)` 与 `(session_id, fork_merge_source)` 建索引；源 JSONL 仍是唯一事实源。freshness 指纹为 `(size, mtime_ns)`；fork-merge 与 portable export 只读命中投影，自由文本与完整 `tool_args` 不进索引。
- **WP4 分叉合并产物失败分型**：封闭原因码 `source_artifact_missing` / `target_registration_conflict` / `lineage_edge_duplicate`；merge report 逐项披露 `artifacts_failed` 与 `artifacts_failure_counts`，不混入决策条目失败。`MergeSourceReport` TypedDict 已显式声明新键。
- **WP5 探测指标隔离**：探测 session 身份白名单（`pi-doctor` / `pi-observability` / `budget-cli` / `budget-report`）不再成为生产 last-wins；`probe_surface_samples` 单独计数，pi_doctor surface 行输出 `probe_samples=1`。
- **WP6 哨兵与契约**：`docs/PI_UPSTREAM_SENTINEL.md` 新增 §12；`docs/PI_UPSTREAM_COMPAT_MATRIX.md` 只改 C20 行与新增 §4.14；`docs/PI_RUNTIME_CONTRACT.md` 新增 §24；新增 `docs/adr/0351-pi-budget-bypass-tail-activation-index.md`（Status: 已实现）。
- 新增：`app/services/chat/decision_log_index.py`、`tests/quality/test_param_description_guardrail.py`、`tests/unit/test_tool_catalog_on_demand_activation.py`、`tests/unit/test_decision_log_index.py`、`tests/unit/test_fork_merge_artifact_failure_typing.py`、`tests/unit/test_pi_surface_metrics_probe_isolation.py`、P6 planning 证据目录。
- 修改：`scripts/pi_tool_description_budget.py`、`app/services/chat/pi_surface_budget_report.py`、`app/services/tool_catalog.py`、`app/services/chat/session_fork.py`、`app/services/chat/portable_session.py`、`app/services/artifact_registry.py`、`app/services/chat/pi_surface_metrics.py`、`app/services/chat/pi_native_surface.py`、`scripts/pi_doctor.py`；参数描述压缩落在 `app/tools/{spatial_query_view_tools,cartography,network_tools,scene_tools,scene_orchestration_tools,cartographic_asset_tools,thematic_authoring_tools,cartography_tools,chart,data_fabric_tools,atlas_export_tools,bivariate_reliability_tools,cartogram_tools,local_stats,subagent}.py` 与 `app/services/gis_harness/tools*.py`；`tests/unit/test_session_fork_merge.py` 只加服务端分型覆盖并修复日期敏感断言。

## 验证命令与输出摘要（Test Evidence）

以下均在本地 worktree 串行/并行度 ≤2 运行；pytest 使用 `--no-cov`；未等待线上 CI。

### WP1 / 预算 Oracle

- `.venv/bin/python -m pytest tests/quality/test_param_description_guardrail.py -q --no-cov` → **10 passed**。
- `python scripts/pi_tool_description_budget.py --check` → exit 0：`description guardrail: OK (tier1<=512, tier2<=640; param<=240/200/160 chars)`。
- `python scripts/pi_tool_description_budget.py`（无参数验收原样命令）→ exit 0，执行 check+report；最终报告：
  - `no_domain_first_turn` tier2 `0/18432` headroom `18432`；dynamic `31649/32768` headroom `1119`，dropped 6
  - `network_turn` tier2 `16910/18432` headroom `1522`；dynamic `31475/32768` headroom `1293`，dropped 8
  - `multi_domain_turn` tier2 `23538/24576` headroom `1038`；dynamic `31353/32768` headroom `1415`，dropped 12
- 12-15 P5 对照（network）：tier2 `1494 → 1522`，dynamic `1273 → 1293`，两道均不更低。当前 master 前置快照（network）为 tier2 `1462` / dynamic `1432`；dynamic 终值低于该临时前置快照，但仍高于任务书要求的 12-15 波参照值；注册面与候选能力不删减。
- 最长 5 个参数描述（压缩前 → 压缩后）：`spawn_subagent.role` 742→160；`webgis_thematic_style_preview.plan` 442→208；`webgis_thematic_style_apply.plan` 442→208；`webgis_map_intent.task_hint` 427→92；`webgis_query_view_preview.definition` 416→239（`webgis_query_view_plan.definition` 同为 416→239）。当前 top-5 实测：239/239/237/236/234，violations 0。

### WP2 按需激活 Oracle

- `.venv/bin/python -m pytest tests/unit/test_tool_catalog_on_demand_activation.py -q --no-cov` → **12 passed**（≥8）。
- 覆盖：declared-domain 命中激活并记录原因；精确工具名命中激活；未命中不进首轮；裸 fresh/sticky/continuity 不触发；泛用英文描述词不触发；装不下披露缺口；硬预算不突破；strict fallback 计数/注册面/tool_search 不变。
- 样例（`query=帮我规划一条路径`, `declared_domains=[network]`）：`b_tail` 以 `declared_domain_hit:network` 激活，`bytes=500`、`reserve_consumed_chars=164`；`c_tail` 不激活，`reason=byte_budget`、`required_bytes=2100`、`budget_chars=2048`、`missing_chars=52`。完整 JSON：`planning/GOAL-20261217-P6-PI-BUDGET-BYPASS-TAIL-ACTIVATION-INDEX/on-demand-activation.sample.txt`。
- `.venv/bin/python -m pytest tests/quality/test_structural_perf_gates.py -q --no-cov` → **7 passed, 1 skipped**；结构性能基线值零改动。

### WP3/WP4/WP5 Oracle

- `.venv/bin/python -m pytest tests/unit/test_decision_log_index.py -q --no-cov` → **12 passed**（≥6），包括重建后与源日志逐条一致、追加失效、同字节重写 mtime 失效、fork-source 投影命中与 index reuse。
- `.venv/bin/python -m pytest tests/unit/test_fork_merge_artifact_failure_typing.py -q --no-cov` → **8 passed**；加上 `tests/unit/test_session_fork_merge.py` 两个服务端分型用例共 **10 个失败分型用例**（≥6）。
- `.venv/bin/python -m pytest tests/unit/test_session_fork_merge.py -q --no-cov` → **23 passed**（review 修复后复跑）。
- `.venv/bin/python -m pytest tests/unit/test_pi_surface_metrics_probe_isolation.py -q --no-cov` → **6 passed**（≥4）。
- 新增 pytest 子集连续两遍：每遍 **50 passed**（round1 20.58s，round2 18.86s；证据 `new-tests-round1.txt` / `new-tests-round2.txt`）。
- 前序摘要中的 “Unresolved regression risk” 已回溯定位为 WP1 压缩期间 `test_spawn_tool_description_documents_role_budgets` 的 role 名消失回归；最终定向复跑 `.venv/bin/python -m pytest tests/unit/test_subagent_team_v4.py::test_spawn_tool_description_documents_role_budgets -q --no-cov` → **1 passed**。

### Pi vendor / doctor / sentinel

- `.venv/bin/python -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -q --no-cov` → **23 passed**。
- `python scripts/pi_doctor.py` → exit 0，`pi_doctor: no FAIL (WARN allowed)`：
  - vendor PASS：pin `v1.8.0-0-g867444aa6`；floor `v1.5.1`；capabilities `17/17`
  - build PASS：rpc entry ready；node `v24.21.0`
  - extension PASS：loads clean；registers 2 tools；constrained_sampling=1
  - surface PASS：`676 tools`；`strict_ratio=638/676 (94.4%)`；`strict_fallbacks_observed=0`；`tier2_budget=16910/18432 (headroom=1522)`；`surface_budget=31475/32768 (headroom=1293)`；**`probe_samples=1`**
  - rpc PASS：handshake/turn/settled ok，9 个关键事件齐
  - env PASS：bridge secret resolvable；entry self-contained
  - continuation PASS：restore seam supported；`export_import_check=ok`；`fork_seam=supported`
  - runtime mode：`native`
- `python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main` → PASS；`main=fd7f04d39`（`v1.10.0-2543-gfd7f04d39`），formal tags 仍为 v1.9.0/v1.9.1/v1.10.0、自 §11 无新 release；协议四文档 byte-identical、`modes/rpc` 不变；隔离 build PASS 56.84s；隔离 pi_doctor PASS；契约 23 passed。结论：不升 pin、不改 floor。§12 已写入 `docs/PI_UPSTREAM_SENTINEL.md`。
- `git diff --check origin/master...HEAD` → exit 0（最终 commit 前复跑记录见 LEDGER）。
- `git diff --name-only origin/master...HEAD` 边界审计：不含 `index.mjs`、`pi_turn_closing*`、`pi_post_dispatch.py`、`prompt.py`、`context_assembly/**`、`python_exec`、评估文件、`CHANGELOG.md`；`vendor/pi` gitlink 无 diff；矩阵 diff 只在 C20 行与 §4.14。

### ruff Oracle（如实披露的唯一未过项）

- `/home/kevin/projects/webgis/webgis-ai-agent/.venv/bin/ruff check app/ tests/ scripts/ main.py manage.py` → **exit 1**，唯一失败：
  `tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001（naive datetime）。
- 该失败在干净 `origin/master` 同命令复现，且 CI pin ruff 0.16.8 与本地 0.17.6 一致；`pyproject.toml` 的 DTZ ratchet 注释明确要求「新增裸 naive datetime 即 lint 失败」，正确修复是给该 python_exec 测试传入 tzinfo。
- 但本目标边界明确禁止 diff `python_exec` 文件；新增 per-file-ignore 又会削弱 ratchet。故本 PR 不越界、不豁免，唯一 ruff 红灯作为并行 P3 占用面的既有基线债如实披露。本 PR 触达的代码/测试文件单文件 ruff 均绿。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 adversarial review subagent（agent `6e093845`，与实现分离）；复审同一 reviewer。结论：**FIX-FIRST → 清偿后 ACCEPT；无未处理 P0/P1**。
- 计数：初审 P0 ×0 / P1 ×1 / P2 ×2 / P3 ×4。
- 逐条清偿：
  - P1-1 描述泛用词可触发 reserve 激活 → 激活显式标识收窄为 query token 精确等于工具名；描述技术词只保留给既有 rank。覆盖 `test_generic_english_description_tokens_do_not_activate`；复审确认 FIXED。
  - P2-1 `MergeSourceReport` 缺三个 WP4 typed keys → 已声明 `artifacts_skipped_conflicts/artifacts_failed/artifacts_failure_counts`；复审确认 FIXED。
  - P2-2 索引 size-only freshness → 升级为 `(size, mtime_ns)`，同 fd `os.fstat`；覆盖 `test_same_size_rewrite_invalidates_index_via_mtime`；复审确认 FIXED。
  - P3-1 fork-source 索引未使用 → `indexed_fork_merge_entries` 热路径走 `(session_id, fork_merge_source)` SQL 索引，rebuild fallback 同集合过滤；复审确认。
- 未清偿项：嵌套对象内层字段描述仍是参数护栏外残余（WP1 口径为 schema 顶层参数）；`--json` 无 flag 会输出两段 JSON（机器消费请显式用 `--report --json`）；artifact merge 整体 IO 失败延续 never-raise 空报告；stat→SELECT 微秒 TOCTOU/粗 mtime 粒度为残余。均非 P0/P1，见 `REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：additive/保守。源 JSONL 写入格式不变；索引为可删除重建派生物；fork-merge 报告字段为加性；激活只在强需求信号下增加首轮候选，不删除注册面或 tool_search 自救通道；strict/fallback 语义未弱化。
- 回滚开关：无新增 runtime flag。回滚方式为 revert 本 PR：参数护栏与激活通道消失、fork/export 回到线性扫描、metrics 回到单 last-wins；`tool_decisions.index.sqlite` 可删除，不影响源事实。
- 残余风险：
  1. 嵌套对象字段描述尚未纳入 WP1 顶层参数护栏，后续可做 schema 递归形状预算。
  2. exact tool-name 只能命中可形成 `[a-z][a-z0-9_:-]{2,}` token 的工具名；真实注册面工具名均满足。
  3. 决策索引 freshness 对同字节重写依赖 mtime 精度；正常 append-only 路径由 size 保证。
  4. 整体 artifact merge IO 失败仍按既有 never-raise 纪律返回空事实集，不伪造成三类型血缘失败。
  5. python_exec DTZ001 是 master/P3 占用面既有红灯，本 PR 未越界修复。

## Out of Scope

- 不升 vendor pin、不改 protocol floor、不改 `vendor/pi` gitlink、不改 `scripts/build-vendor-pi.sh`。
- 不改 `index.mjs`、`pi_turn_closing*`、`pi_post_dispatch.py`、`prompt.py`、`context_assembly/**`、地图前端、评估文件、`CHANGELOG.md`。
- 不改结构性能基线值或 Debt Ratchet 基线（P2 所有）；不修复 python_exec 文件（P3 所有）；不处理 P1 的派生文件刷新/CHANGELOG。
- 不合并 PR、不等待线上 CI；real-provider nightly secret 仍未 armed，仅记录。

## 字段核对清单

- [x] 标题含 `<type>(<goal-id>)` 与 ADR 编号
- [x] 来源：任务书可追溯，baseline sha + 比对结论，Dedup 结论
- [x] 根因与证据：含 `file:line` 级证据
- [x] 改动清单：新增/修改文件与关键契约成文
- [x] 验证命令：可原样复制复跑，含输出摘要与两遍一致结论
- [x] Review 意见与清偿：P0/P1 全清偿，逐条可追溯
- [x] 风险与回滚：兼容性结论 + 回滚方式
- [x] Out of Scope：边界成文
