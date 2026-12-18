# ADR-0351：Pi 参数描述护栏、密集面尾部按需激活、决策日志索引化、合并失败分型与探测指标隔离

**Date:** 2026-12-17
**Status:** 已实现
**Branch:** `zcode/p6-pi-budget-bypass-tail-activation-index-20261217-b828b3f9`
**Baselines:** ADR-0347（预算治理与 fork-merge）· ADR-0344（分叉族 v2）· origin/master `b828b3f9` · vendor pin v1.8.0（gitlink `867444aa6`，不变）· floor v1.5.1（不变）

## Context

ADR-0347 的 PR_BODY 如实留下四项未清偿与一项残余：

- **P3-20**：预算护栏只覆盖工具说明，不覆盖参数描述 —— 长参数描述可绕过
  description cap 重新吃掉 schema 预算；
- **残余风险**：1KB 装入保留带使密集面尾部 1–2 件 tier-2 工具不进首轮投影，
  虽然注册面与 tool_search 不变，但首轮可达性下降；
- **P3-18**：决策日志读取仍是全文件线性扫描；fork-merge 的产物血缘重建
  失败没有独立分型；
- **P3-17**：pi_doctor / pi-observability 的预算探测会覆盖生产 metrics 的
  last-wins surface projection。

上游侧，v1.9.x/v1.10.0 的 §3 六步评估已在既有哨兵章节清偿；本波只复跑
`v1.8.0 → main`，不升 pin、不改 floor。

## Decision

1. **参数描述护栏（WP1）**：把 schema 顶层每个 LLM-facing 参数描述纳入
   长度上限，按工具参数个数分级：≤5 参数 240 字符、6–10 参数 200 字符、
   >10 参数 160 字符。依据：高 arity 工具的描述总量随参数数线性增长，
   单参数必须比工具说明更严；该分级仍允许一个 typed 合同参数携带紧凑
   形状说明。测量单一来源 `pi_surface_budget_report.param_description_inventory`
   （三条注册通道最终同一 schema 面），`scripts/pi_tool_description_budget.py
   --check` 同时执行工具说明与参数描述两道闸，超限提示精确到
   `tool.param` 与超出字符数。当前超限描述做不改语义压缩，超限项为 0。

2. **密集面尾部工具按需激活（WP2）**：tier-2 候选因保留带错过
   `pack_ceiling` 时，仅在强当前需求信号下重试激活：declared-domain hit
   （`declared_domain_hit:<domain>`）或查询 token 精确命中工具名本身
   （`explicit_tool_intent`）。裸 fresh-keyword、sticky/surface continuity、
   工具描述里的泛用英文词不触发 —— 否则 canonical 密集面会确定性耗尽
   保留带，结构门退化。激活仍受硬预算约束、按原贪心序装入；装得下则
   记录激活原因、字节与 reserve 消耗，装不下则在 `not_activated` 中
   逐项披露缺口，不伪造激活。

3. **决策日志只读索引（WP3）**：`tool_decisions.jsonl` 写入格式与事实源
   不变；新增可删除重建的 SQLite 派生索引 `tool_decisions.index.sqlite`，
   按 `(session_id, round)` 建复合索引，并为 fork-merge 的 source 二级幂等
   键建辅助索引。索引仅携带白名单投影（自由文本与完整 tool_args 不进
   索引）。源日志 append-only，索引以 `(size, mtime_ns)` 作 freshness
   指纹（覆盖同字节数重写），缺席/损坏/落后即全量重建并原子替换。
   fork-merge 与 portable session export 改走索引；一致性测试验证重建后
   与源日志逐条一致。

4. **fork-merge 产物失败分型（WP4）**：产物血缘重建失败从决策条目中拆出，
   三个封闭原因码：`source_artifact_missing`（血缘输入在来源与目标账本都
   不存在）、`target_registration_conflict`（目标同 id 登记事实不一致，
   target 胜出）、`lineage_edge_duplicate`（来源 inputs 重复同一边）。合并
   报告 `artifacts_failed[]` 逐件披露 artifact/input/reason/detail，
   `artifacts_failure_counts` 聚合计数；同 id 且登记逐字段一致仍是幂等
   `skipped_existing`，不算失败。

5. **探测流量与生产指标隔离（WP5）**：`pi-doctor` / `pi-observability` /
   `budget-report` / `budget-cli` 为封闭探测会话名单。这些会话的 surface
   projection 不进生产 `last_surface_projection`；metrics snapshot 单列
   `probe_surface_samples` 与 `last_probe_surface_projection`。pi_doctor
   surface 域 facts 增 `budget_probe_samples`，文本输出显式携带
   `probe_samples=N`。生产会话即使名字含 `probe` 也不被误排除（精确匹配）。

6. **哨兵与文档（WP6）**：`scripts/pi_upstream_sentinel.py --from v1.8.0
   --to main` 复跑。main=`fd7f04d39`（v1.10.0-2543，无正式 release tag），
   领先 v1.8.0 4422 commits；协议四文档逐字节零 diff，modes/rpc 零变更；
   隔离构建 PASS、pi_doctor 隔离域 PASS（vendor WARN 为 pin 不一致预期口径）、
   双契约测试 23 passed。结果写 `docs/PI_UPSTREAM_SENTINEL.md` §12；矩阵只
   更新 C20 行与 §4.14；pin `867444aa6` 与 floor `v1.5.1` 不变。

## Consequences

- 参数描述不再是预算护栏旁路；后续参数说明漂移会由 `--check` 在 CI/本地
  直接定位到 tool.param。
- 密集面尾部工具的可达性恢复为「有强需求才付出 reserve」：无需求不牺牲
  基线投影，需求真实存在时不伪装缺失；装不下永远如实披露。
- 决策日志读取热路径不再需要为单会话查询扫描/解析全量 JSONL；索引损坏
  不是故障源（可重建），源 JSONL 仍是唯一事实。
- fork-merge 的产物问题可以按 artifact 与原因码定位，不再被决策合并计数
  掩盖；重复合并不把既存冲突洗成静默 skip。
- 生产面板不再被 doctor/observability canonical 探测面覆盖；探测样本仍
  可观测，满足「隔离但不隐身」。
- 不升 pin、不改 floor、不消费未发布上游 API。

## Verification（要点；全量证据见 PR_BODY 与 planning/LEDGER.md）

- `tests/quality/test_param_description_guardrail.py`：10 passed；当前参数
  描述超限项 0。压缩前最长的 5 项逐项对照：`spawn_subagent.role`
  742→160、`webgis_thematic_style_preview.plan` 442→208、
  `webgis_thematic_style_apply.plan` 442→208、`webgis_map_intent.task_hint`
  427→92、`webgis_query_view_preview.definition` 416→239（另一个
  query-view definition 同为 416→239）；压缩后注册面最长 5 项为
  239/239/237/236/234。
- `tests/unit/test_tool_catalog_on_demand_activation.py`：12 passed（命中
  激活并记录原因、未命中不进首轮、装不下不激活并披露、预算未突破）。
- `tests/unit/test_decision_log_index.py`：12 passed（session+round 键、
  重建逐条一致、追加失效重建、坏行一致跳过、fork_merge 投影、源字节不变）。
- `tests/unit/test_fork_merge_artifact_failure_typing.py`：8 passed +
  `test_session_fork_merge.py` 新增 2 个服务端报告用例。
- `tests/unit/test_pi_surface_metrics_probe_isolation.py`：6 passed（探测不
  覆盖生产、样本单列、非 probe 生产会话不误伤、compute_turn_active_tools
  接线证明）。
- 哨兵报告：`planning/GOAL-20261217-P6-PI-BUDGET-BYPASS-TAIL-ACTIVATION-INDEX/sentinel-v1.8.0-to-main-20261217.md`。
