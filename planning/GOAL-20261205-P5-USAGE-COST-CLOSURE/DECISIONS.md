# DECISIONS — GOAL-20261205-P5-USAGE-COST-CLOSURE（ADR-0329）

## D1 带外记录的存储：只落 `chat_usage_records`，不写 `chat_turn_runtime`

任务书允许「复用既有表结构、不新建表」。实测约束（subagent B）：

- `chat_turn_runtime.status` 有 DB 级 `ck_ctr_status` 闭词表 CheckConstraint（`db_model.py:1111-1115`；迁移 g5201 同款）——新词 `host_out_of_band` 在 Postgres/SQLite 两侧都会 IntegrityError；放开词表必须新迁移，而 P1 本波占 `migrations/**`（任务书：本目标不得新增迁移）。
- 即便复用既有 status 词，合成 turn 行还会：①进入 budget admission 的无过滤 cumulative/`last_input` 聚合（`session_model_service.py:233-256`）→ **改变 admission 语义（红线）**；②`_latest_receipt` 把带外行当「最近 turn 回执」暴露到 /model 面与工具面；③J0 journey 的 `recent_turns[-1].complete + requested_model=="g37-b"` 谓词有被挤位风险。

→ 裁决：带外记录只写 `chat_usage_records`（既有表、无 status 闭词表约束），合成 `turn_id="oob:<caller>:<hash(event_id)>"` + `call_seq=0`，既有 `(turn_id, call_seq)` 唯一约束即幂等键；`oob:` 为保留命名空间（真实 vendor turn id 不以此开头）。汇总侧 `out_of_band_usage_totals` 列聚合成本/计数（全量准确），token 分项有界窗口（200 行）求和并如实标 `tokens_truncated`。

## D2 Pi 侧 cost 的 cost_source 标注：estimated（与任务书字面的偏差）

任务书：「Pi 侧条目若 vendor 已给 cost 则标 provider」。实测（subagent B 四方交叉印证）：vendor UsageEntry 的 usage.cost **不携带 `totalFromProvider` 标志**；cache_warm 条目的 cost 来自 vendor models.json 目录价 —— 与 message 路径上 `totalFromProvider=false` 的 cost 同源，而宿主对后者既有口径就是 **estimated**（`usage_ledger.py:262-263`：「runtime 目录价估算(Pi models.json 价目)」）。

→ 裁决：Pi 侧条目 cost 按 vendor 目录价口径记 `estimated`；mapper 加性提取 `cost.totalFromProvider`（现网恒 None），未来条目携带 `true` 时如实升级 provider（消费方零改动，测试 `test_pi_ledger_cost_accumulation_and_replay` 锚定）。理由：任务书自身的红线「不写假值」优先 —— 把 vendor 目录价标注为 provider 账单是假值。`pi_side`/`out_of_band` 披露块分列来源计数，审计可对账。

## D3 会话归属：ContextVar 而非传输协议扩参

既有 5 处 classify 测试桩都是 2 参签名（`tests/unit/test_pi_decision.py` ×3、`test_pi_decision_wiring.py` ×2、`tests/unit/chat/test_pi_decision_assist_transport.py` ×1）；协议加 `session_id` kwarg 会全量破坏。→ `pi_decision_assist_transport` 暴露 `bind_out_of_band_scope(session_id)` ContextVar，生产接线层（`pi_decision_wiring.assist_map_request_intent`，生产唯一入口，`map_plan_tools.py:182` 始终传 scope=sid）在 assist 调用期间绑定；归属缺席 → 诚实跳过入账并留 INFO 诊断（不写无主行）。

## D4 宿主侧调用点清单（subagent A 审计全量裁决）

| # | 调用点 | usage 现状 | 裁决 |
|---|---|---|---|
| 1 | `pi_decision_assist_transport.classify`（:231 wait_for；:248 提取） | 提取但仅进 decision meta | **本波接入**（caller=decision_assist；先于解析 → 回落路径有账；超时/无 usage 诚实不记） |
| 2 | `plan_orchestrator.make_plan`（:767 planner.call_llm） | **丢弃** | **本波接入**（caller=planner；session_id 在签名内；解析失败也有账） |
| 3 | `execution_engine._generate_title`（:1048） | 仅 TurnEvidence 日志 | **本波接入**（caller=title_generator；evidence 面保持不变） |
| 4 | `gis_harness/intent_semantic.extract_slots_with_llm`（:1209） | 丢弃 | **缓记**：无私有会话归属通道（签名只有 query）+ 私有线程事件循环；接入需改 harness 调用链签名（涟漪越波次边界）。coverage `not_included` 如实披露 |
| 5 | `simulation/whatif/prescriptive_advisor.advise_with_narrative`（:490） | 丢弃 | **缓记**：同上（签名无会话通道；工具链传参涟漪）。coverage 披露 |
| 6 | `tools/spatial_reasoning._call_llm_real`（:249） | 丢弃 | **缓记（所有权）**：`app/tools/**` = P4 波次所有（DEDUP_MATRIX C 行）；coverage 披露 |
| 7 | `execution_engine` 主循环非流式（:1655）/流式（:2478） | 仅 TurnEvidence 日志 | **非带外**：legacy 宿主引擎主路径（生产主路径 = Pi 桥，已在 g37 账本）；按带外口径入账语义错误，保持 evidence-only，coverage 披露 |

## D5 summary 合流的 budget 块：保持 host-only

`budget.used/remaining` 继续只算真实 turn（admission 权威 g37）；带外与 Pi 侧增量只进 totals/cost 与披露块。`webgis_session_budget_status` 工具从 totals 重算展示性 remaining 时会看到合流值 —— 展示更完整，admission 权威未动（ADR-0329「不做预算 admission 变更」边界）。

## D6 WP3 投影落点：runtime `vendor_diagnostics` 块

任务书「进入 decision_log / runtime 块」→ 落 runtime 的 `vendor_diagnostics`（typed_projection 自动携带 `usage_recorder` 块：count/status/reason_code/last_observed_at）。decision 侧的 `usage_recorder_unavailable` 语义（能力态）已由 ADR-0326 的 `continuation.last_usage` 五态出口覆盖，本波不重复投影。`last_observed_at` 是宿主接收时刻（stderr 行无 vendor 事件时间）—— 诚实观察时间，不编造。
