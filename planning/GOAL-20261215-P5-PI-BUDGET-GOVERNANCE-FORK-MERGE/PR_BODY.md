# PR: feat(p5): Pi 上下文预算治理（装入保留带、说明长度护栏、预算报告、装入稳定性）+ 分叉族合并 + 哨兵复跑（ADR-0347）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261215-P5 任务书（P5 ｜ 最新 Pi 结合：上下文预算治理 + 分叉族合并 + 预算临界护栏 + 哨兵复跑，八工作包）
- Baseline：`origin/master @ 314a441fa5df9c7fd58332680bd2dfd87d179f2a`（2026-12-15，执行时实测未前移；vendor pin v1.8.0 `867444aa6` 不变，floor v1.5.1 不变）
- Dedup：open PR #2456（P1 依赖/门禁波）、#2457（P3 python-exec 波）零接触（本波独占 `tool_catalog.py`/`session_fork.py`/`session_model_views.py` 仅新增端点/`pi_doctor.py`/`fork-tree-panel*.tsx` 仅新增动作/chat.json 仅新增键）；12-10/12-12 P5 瘦身与自适应预算为**余量治理**先例，本波不重复瘦身方向；「跨分叉族会话合并」为 12-13 波未入选候选，本波首次实现

## 根因与证据（Problem Evidence）

1. **两道 schema 预算贴边**：`app/services/tool_catalog.py:241`（tier-2 18432 字符自适应）与 `app/services/chat/pi_native_surface.py:377`（动态面 32768）。实测（`pi_surface_budget_report`，量纲=字符数）：tier-2 network 余量 158 / multi 142、动态面 network 18 / no_domain 75 / multi 121 —— #2446 PR_BODY 自认「仍在临界（既有设计）」。
2. **临界不可由压缩解除**：按序贪心（skip-not-break）回填使均衡余量 < min(未装入候选 schema)。实测各面最小未装候选：tier-2 network 716（`network_temporal_inspect`）、mapspec 284（`webgis_layer_remove`）、动态面 network 561（`fetch_dem`）—— 纯压缩在任何有候选的面上都到不了 1KB（BASELINE.md §2 实证）。
3. **structural gate 基线即红**：`tests/quality/test_structural_perf_gates.py::test_context_schema_bytes_gate[multi_domain_turn]` 实测 39940 > 39467（+473 = #2446 为检索加长的 tier-1 说明；其 PR_BODY 明认「在基线就是红的」）。
4. **分叉族无合并通道**：`session_fork.py` 仅有 fork/fork-compare/fork-tree；12-13 波记录合并为未入选候选 —— 分叉出去的决策/用量/产物无回主会话通道。
5. **护栏缺位**：`webgis_component_update` 说明 1307 字符（历史最大）、`spawn_subagent` 1009、`vector_change_proposal_create` 804，无任何长度闸。

## 改动清单（Architecture & Files）

- **装入保留带（WP2 核心）**：tier-2 贪心在 `预算 − reserve` 收口（`TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB`，默认 1KB，`=0` 精确回滚）→ `预算 − 占用 ≥ 1KB` 按构造；动态面同构（`PI_SURFACE_HEADROOM_RESERVE_KB`）。代价如实披露：密集面尾部 1-2 件 tier-2 不进首轮投影（自救/发现通道不变；ADR-0339 WP4 同方向先例）；多域饱和轮 count 门 55 不涨。
- **说明长度护栏 + 压缩（WP2）**：tier-1 ≤512 / tier-2 ≤640 字符；护栏测试 `tests/quality/test_tool_description_guardrail.py` + CLI `scripts/pi_tool_description_budget.py --check|--report [--json]`（gitignore 白名单入库）；测量单一来源 `app/services/chat/pi_surface_budget_report.py`（spy 包装真实贪心，doctor/端点/闸/前端四消费方同源）。压缩三件历史违例（不改语义）：`webgis_component_update` 1307→615、`spawn_subagent` 1009→压缩（role 预算清单移入 role 参数描述）、`vector_change_proposal_create` 804→压缩（中英去重保检索词）。
- **预算报告（WP3）**：pi_doctor surface 域 budget facts（`tier2_budget=16938/18432 (headroom=1494, evicted=9); surface_budget=31495/32768 (headroom=1273, dropped=8)`，--json 可读）；`GET /chat/sessions/{id}/pi-observability` 加性 `tool_budget` 块（`asyncio.to_thread` + 模块级测量锁，忙时 typed `measurement_busy`）；前端 `PiObservabilityPanel` 预算区（原生 SVG 双条 + 挤出名单，键盘可达，chat.json 两语种只新增键）。
- **装入顺序稳定性（WP4）**：tier-2 rank `(-显式标识符命中, min(域排名), front_door, name)` 与 V3 `(-score, name)` 全序（name 兜底）写明并测试（双目录实例逐位一致 + canonical 查询单一来源断言）。
- **分叉族合并（WP5/WP6）**：`POST /chat/sessions/{id}/fork-merge {source_session_ids}`（1..8 条目级非空；`require_owned_session` + `get_current_user` 双守卫；**两阶段**：全部校验先于任何 mutation/记账）。冲突策略（详见 `PI_RUNTIME_CONTRACT.md` §23.4）：决策日志按 ts 升序跨来源归并追加 + `tool_args.fork_merge` 来源标注 + 幂等双保险（一级「内容+扫描序位置」指纹 `session-fork:merge-index` alias；二级 target 日志现场键兜底裁界/读失败）；产物以来源登记为准（status/replaces/created_at/inputs 保留，血缘边随落地重建，同 id 跳过）；用量行 turn_id 改写 `mg-<sha256(target|turn)[:16]>`（掺 target 防跨 target 撞全局唯一键；`mg-` 行不随链式合并再传播）；**检查点不合并**（契约 §18.2/§21.3）+ 只读 revalidate 披露（`checkpoint_merged=false`）；族判定 = 真族根（meta 链上行，depth ≥2 可合并回族根）；合并事件 `session_merged` 入决策日志。前端 fork-tree-panel「当前会话 = 族根」时分叉节点呈现合并动作 + 结果摘要（幂等/检查点披露如实）。
- **哨兵复跑（WP7）**：`--from v1.8.0 --to main`（main=`43445a305`，v1.10.0-1586，无正式 tag，领先 3465 commits）：协议四文档逐字节零 diff；隔离构建 PASS、doctor 全 PASS、契约 23 passed → **不升 pin、不改 floor**（SENTINEL §11 + planning 报告原文）。
- **文档（WP8）**：矩阵只改 C20 行（ADR-0347 第九波补记）+ 新增 §4.13（H33–H37）；ADR-0347；`PI_RUNTIME_CONTRACT.md` §23；BASELINE/DECISIONS/LEDGER/DEDUP_MATRIX/PLAN 落盘。
- 新增：`pi_surface_budget_report.py`、`scripts/pi_tool_description_budget.py`、`tests/unit/test_session_fork_merge.py`（21 用例）、`tests/unit/test_pi_headroom_reserve.py`（7 用例）、`tests/quality/test_tool_description_guardrail.py`（2 用例）、ADR-0347。
- 修改：上列各文件；派生文件按生成器再生成（`openapi.json` 快照显式闸两轮刷新，**BREAKING=0**（paths +1/removed 0）；api-docs / endpoint-scope-matrix / quality 链）；`tests/unit/test_pi_surface_budget.py` 两处适配（info 加性键、贪心语义隔离保留带 env）。

## 验证命令与输出摘要（Test Evidence）

- `.venv/bin/python -m pytest tests/unit/test_session_fork_merge.py tests/unit/test_session_fork.py tests/test_api_auth_required.py tests/quality/test_structural_perf_gates.py tests/quality/test_tool_description_guardrail.py tests/unit/test_pi_headroom_reserve.py tests/unit/test_pi_surface_budget.py tests/unit/test_audit4_catalog_and_discovery.py tests/unit/test_tool_catalog_adaptive_tier2.py tests/unit/test_pi_surface_metrics.py tests/unit/test_tool_catalog.py -q --no-cov` → 第一遍 **147 passed 1 skipped**；review 清偿后第二遍（+tests/unit/gis_harness/test_components.py）**167 passed 1 skipped**
- `.venv/bin/python -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -q --no-cov` → **23 passed**（137.50s）
- `.venv/bin/python scripts/pi_doctor.py` → **8 域全 PASS**，surface 域含 `tier2_budget=16938/18432 (headroom=1494, evicted=9); surface_budget=31495/32768 (headroom=1273, dropped=8)`
- `python scripts/pi_tool_description_budget.py --check` → `description guardrail: OK (tier1<=512, tier2<=640 chars)`
- `pnpm run test`（frontend，全量）→ **809 files / 7498 passed**；`pnpm run lint` exit 0；`pnpm run typecheck` exit 0
- `ruff==0.16.8 check app/ tests/ scripts/ main.py manage.py` → **本波文件全绿**；8 项失败中 5 项为**干净 master 同口径复现的既有失败**（`tests/unit/chat/test_session_fork_tree_endpoint.py:237` F401、`tests/unit/test_data_fabric_pagination_contract.py:18` F401、`tests/unit/test_model_catalog_drift_check.py:153` F821、`tests/unit/test_pi_continuation_restore.py:352/400`），3 项为本波新文件问题已修复
- `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`（显式闸刷新）→ 复跑 **15 passed**；快照 diff **paths +1 / removed 0 = BREAKING 0**
- `python scripts/refresh_derived_artifacts.py --check` → 其余各项 PASS（api-docs/scope-matrix/contract 快照/quality 链/mypy 棘轮/generated-artifacts）；**3 项既有漂移如实记录、本波零接触**：`lockfile-freshness`（本地 uv 0.13.1 重编译与提交版解析漂移 celery 5.7.0→5.6.3 等，`requirements.lock` 为 P1 依赖波文件未动）、`frontend-behavior.json`（@behavior 扫描 800 文件上限截断——仓库前端测试文件 811>800，基线即如此，本波零新增前端测试文件）、`RELEASE_READINESS`（随前两项证据链）；`requirements.lock` / `docs/integration/*` 终态与 origin/master 零 diff
- 纪律：本地串行；定向命令 `--no-cov`；不等线上 CI
- **关键 Oracle 验证连续两遍一致**：核心子集两遍（147 → 167 passed）；`test_api_compatibility` 刷新前后两遍（14+1 skip → 15 passed）

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读 + /tmp 可复现实验，独立于实现者）；结论：**FIX-FIRST** → 清偿后关键路径复跑全绿
- 计数：P0 ×1 / P1 ×3 / P2 ×6 / P3 ×10
- 逐条清偿（详见 ADR-0347 Independent Review 节）：
  - `P0-1 requirements.lock 工作树删除 → git checkout 还原，终态零 diff`
  - `P1-2 指纹记账先于校验 → 中途 404 回滚后重试静默丢决策（已复现）→ 两阶段重构 + test_merge_validation_failure_does_not_lose_decisions`
  - `P1-3 同来源跨 target 合并 IntegrityError 500（已复现）→ 派生 id 掺 target + test_merge_same_source_into_second_family_session`
  - `P1-4 护栏 CLI 被 /scripts/* gitignore 吞掉 → check-ignore 实证 → 白名单负条目`
  - `P2-5 端点类级 monkeypatch 并发面 → 模块级测量锁（busy typed）+ asyncio.to_thread`
  - `P2-6 depth≥2 合并恒 422 → 真族根（_family_root_deep）+ test_merge_depth2_fork_into_root_ok`
  - `P2-7 链式合并逐级翻倍 → mg- 行不再传播 + test_merge_chain_does_not_repropagate_merged_rows`
  - `P2-8 index 裁界/读失败丢指纹 → 二级判重键（target 日志现场重建）`
  - `P2-9 artifact_registry 签名挤行 → 恢复`
  - `P2-10 merge-index 读-改-写无锁 → mutation_session_lock`
  - `P3-11 docstring 前置条件措辞 / P3-13 canonical 三处一致性断言 / P3-14 撤销未实现承诺 / P3-15 本地副本测试改生产行为+恒真断言修复 / P3-16 env 钉住 / P3-19 全空白 typed 422（schema 条目级+服务层）`
- 未清偿项（如实 + 归属）：`P3-12`（桥直接赋值 vs set_tool_registry——诊断面轻量注入，finally 还原）、`P3-17`（端点探测计入生产 metrics/receipt，probe session id 隔离，面板口径已注明）、`P3-18`（决策日志线性扫描为既有面、artifacts 失败无独立分型）、`P3-20`（参数描述为护栏未覆盖旁路，§23.2 范围即「说明」）—— 改动面与收益不匹配或属既有面既有约束，归后续波次

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部加性——新端点/新端点块/新 facts/新 i18n 键（零删改）/新 alias（`session-fork:merge-index`）/新决策词表（`session_merged`）/新派生 id 空间（`mg-` 前缀）；OpenAPI BREAKING=0；`structural_baselines.json` 零改动（gate 回绿靠保留带而非抬基线）
- 回滚开关：`TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB=0` / `PI_SURFACE_HEADROOM_RESERVE_KB=0` → 精确既有贴边行为（测试钉住）；fork-merge 无开关（新端点不调用即不存在）
- 残余风险：保留带使密集面尾部 1-2 件 tier-2 不进首轮投影（候选仍在注册面，list_available_tools / tool_search 不变）；端点预算探测计入生产 metrics（probe session id 隔离）；canonical 观测查询为单域代表口径（面板已注明）

## Out of Scope

- 跨分叉族的**族间**合并（不同 family root 之间）——本波仅同族 fork→主会话
- 参数描述（param descriptions）长度护栏——本波护栏范围 = 工具说明（review P3-20 记录）
- requirements.lock / docs/integration 基线漂移（lockfile 解析漂移、@behavior 800 上限、RELEASE_READINESS 证据链）——P1 依赖/门禁波所有，本波零接触
- 升 pin / 改 floor / PI_JOURNEY_E2E（哨兵 §3 第 4 步留升级 PR 义务）
- P1（#2456）依赖与门禁、P2 分片、P3（#2457）python-exec、P4 色带/会签：零接触
