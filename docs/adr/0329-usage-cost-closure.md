# ADR-0329 — 用量与成本闭环：宿主侧带外调用入账、Pi/model_runtime 用量合流、cost_source 真实来源

**Date:** 2026-12-06
**Status:** 已实现
**Branch:** `zcode/p5-usage-cost-closure-20261205-fdb208fb`
**Baselines:** ADR-0326 · ADR-0319 · `origin/master` `fdb208fb4` · vendor pin `v1.8.0`

## Context

ADR-0326 落地了用量观测管道（vendor `pi.appendUsage` → `entry_appended` → Pi 台账/检查点投影），但「用量 → 成本 → 可见」链路仍是开环：

1. **宿主侧带外调用不入账**：宿主进程绕过 vendor/Pi 主循环直连 provider 的模型调用（决策辅助 classify / 规划 LLM / 标题生成等）的 usage 被丢弃或只进 evidence 日志 —— 全量审计见 `planning/GOAL-20261205-P5-USAGE-COST-CLOSURE/DECISIONS.md` D4（7 处调用点逐点裁决）。
2. **两套账本并存不合流**：`model_runtime/usage_ledger.session_usage_summary`（turn 级 DB 账本）不含 Pi 台账（`pi_usage_ledger`，vendor cache_warm/扩展 appendUsage 条目），也不含带外记录；`cost_source` 长期落在 schema 默认 `unknown`。
3. **typed 投影缺口**：`usage_recorder_unavailable` 的 stderr 诊断行（ADR-0326 留给后续 PR）没有结构化出口。

硬约束（实测，见 BASELINE/DEDUP_MATRIX）：`chat_turn_runtime.status` 有 DB 级 `ck_ctr_status` 闭词表；P1 波占 `migrations/**`（本目标不得新增迁移）；vendor UsageEntry 的 cost 无 `totalFromProvider` 标志；字段契约闸快照响应模型**声明字段**。

## Decision

### 1. 带外入账：`chat_usage_records` 单表 + 合成幂等键（不迁移、不新建表、不写 turn 行）

- 新带外族（`model_runtime/usage_ledger.py`）：`out_of_band_turn_id`（`oob:<caller>:<sha256(event_id)[:32]>`，确定性）、`build_out_of_band_fact`（OpenAI 兼容 usage → `MessageUsageFact` + `usage_recorded`/`usage_unknown` 闭合状态词；usage 对象缺席 → 不记）、`persist_out_of_band_record`（独立短事务）、`record_out_of_band_call`（调用点便捷入口，fire-and-forget、never-raise）、`out_of_band_usage_totals`（汇总聚合）。
- **只写 `chat_usage_records`**（`oob:` 保留命名空间 + `call_seq=0`，既有唯一约束即幂等键 —— 同事件重放不重复累计）。**不写 `chat_turn_runtime`**：其 status 闭词表无带外语义（放开必须迁移，被 P1 占用），且合成 turn 行会改变 budget admission 的 cumulative/`last_input`、污染 `_latest_receipt` 回执面与 J0 谓词 —— **预算 admission 语义（g37）保持只看真实 turn**。
- 成本：provider 报价（`cost.totalFromProvider=true`）> 价格表估算（盖 `PRICE_TABLE_VERSION` 版本戳）> None（缺价不写假值）。
- token 分项有界窗口（200 行）求和，超出如实标 `tokens_truncated`（成本/计数走列聚合，全量准确）。

### 2. 接入点（本波 3 处；其余如实披露或缓记）

- `decision_assist`：classify 响应一到达即入账（**先于答案解析** → 解析/验题 typed 回落同样有账；超时/网络失败无 usage → 诚实不记）。会话归属经 `bind_out_of_band_scope` ContextVar 由生产接线层绑定（传输协议签名不变）。
- `planner`（`make_plan`）、`title_generator`（`_generate_title`）：`record_out_of_band_call` 单点接入。
- 缓记（有 usage 但结构性无会话归属或越波次所有权）：intent slot 抽取、what-if narrative、`spatial_reasoning`（`app/tools/**` = P4 所有）；legacy 宿主引擎主循环两点**非带外**（生产主路径 = Pi 桥，已在 g37 账本）。`session_usage_summary.coverage.not_included` 逐项披露。

### 3. 两套账本合流 + `cost_source` 闭合四态

- `session_usage_summary`：merged totals = 宿主 turn（SQL 聚合）+ 带外记录（列聚合）+ Pi 台账（`session_usage_projection`，snake→camel 换算）；成本 = 全部已知部分之和；`cost_source` 按**贡献来源标签集**闭合计算（与 `TurnUsageCollector.cost_view` 同口径）：全 provider → `provider`；全 estimated → `estimated`；掺 unknown 或多源 → `mixed`；空/全未知 → `unknown` 且 `cost_total_micro_usd=None`。
- **Pi 侧 cost 标 `estimated`（不标 provider）**：vendor UsageEntry 的 cost 来自 models.json 目录价（无 `totalFromProvider` 标志，四方交叉印证），与宿主对 message 路径同一厂商目录价的既有口径一致（usage_ledger.py「runtime 目录价估算」）；mapper 已加性提取该标志，未来条目携带 `true` 时如实升级。`out_of_band`/`pi_side` 披露块分列来源计数，可审计。
- 合流披露走 `extra="allow"` 未声明键（`out_of_band`/`pi_side`/`coverage` 更新）与 `continuation.usage_summary`（Dict 加性键）—— **字段契约快照零漂移，typed 字段只增不改、本波 schema 文件零改动**。
- `budget` 块保持 host-only（D5，见 DECISIONS.md）。

### 4. `usage_recorder_unavailable` stderr 的 typed 投影（C25 同款口径）

`pi_rpc_client.py` 新增 `classify_usage_recorder_diagnostic`（纯函数，只钉 `[webgis-tools][usage-recorder]` 锚点行形态）：状态 ∈ 既有闭合三值词，`reason_code` ∈ `append_usage_missing` / `append_usage_rejected` / `incomplete_usage_refused` / `unknown`（诚实未知不猜）；`PiStderrDiagnostics` 环增逐行宿主接收时刻（有界同步裁剪），`typed_projection()` 增 `usage_recorder` 块（count/status/reason_code/`last_observed_at`=ISO UTC **宿主接收时刻** —— stderr 行无 vendor 事件时间，不编造）。自由文本与原始行照旧不出进程；runtime `vendor_diagnostics` 自动携带。

## Consequences

- 正面：会话级「用量 → 成本 → 来源」闭环可见（/usage 与 /runtime 两面）；带外回落路径可审计；Pi 台账成本首次进入成本合计；契约与迁移面零变更。
- 取舍/边界：带外 token 分项超 200 行时如实降级为截断披露；预算 admission 不含带外/Pi 侧（展示面更完整、admission 权威不变）；`oob:` 前缀成为 turn_id 保留命名空间；Pi 侧目录价成本标 estimated 属诚实口径选择（可随 vendor 未来携带 totalFromProvider 自动精确化）。
- 不做（Out of Scope）：预算 admission 变更、跨项目成本分摊、新端点、迁移、intent_slots/whatif/spatial_reasoning 的接入（无会话归属通道/越波次所有权，留 follow-up）。
