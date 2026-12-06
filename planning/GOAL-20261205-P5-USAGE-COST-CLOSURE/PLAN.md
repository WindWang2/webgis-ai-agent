# PLAN — GOAL-20261205-P5-USAGE-COST-CLOSURE（ADR-0329）

> 目标：把 12-04 落地的用量管道变成「用量 → 成本 → 可见」闭环。
> 完成条件（Oracle）见任务书验收清单；goal-loop 纪律执行，验收不过不结束回合。

## WP1 宿主侧带外调用入账

- 新 `usage_ledger.py` 带外族（不改既有函数语义）：
  - `out_of_band_turn_id(caller, event_id)`：合成 `oob:<caller>:<sha256[:32]>`（≤53 字符，确定性 → 幂等键）；
  - `build_out_of_band_fact(usage, ...)`：OpenAI 兼容 usage → `MessageUsageFact` + 闭合状态词（usage_recorded / usage_unknown；usage 对象缺席 → None fact，诚实不记）；
  - `persist_out_of_band_record(...)`：**只写 `chat_usage_records`**（kind=assistant、call_seq=0、合成 turn_id）——不写 `chat_turn_runtime`（`ck_ctr_status` 闭词表无带外语义 + budget admission/回执面/J0 谓词污染风险，见 BASELINE #3）；成本 provider 报价 > 价格表估算（盖版本戳）> None；
  - `spawn_out_of_band_persist` / `record_out_of_band_call`：fire-and-forget、never-raise；
  - `out_of_band_usage_totals(db, session_id)`：成本/计数走列聚合（全量），token 分项从最近 200 行 usage_json 求和，超出如实标 `tokens_truncated`。
- 调用点接线（subagent A 清单裁决，详见 DECISIONS.md）：
  - `decision_assist`（我所有）：classify 响应一到达即入账（先于解析 → 回落路径有账）；会话归属经 `bind_out_of_band_scope` ContextVar 由 `pi_decision_wiring` 绑定（传输协议 2 参签名不变 → 既有 5 处测试桩零破坏）；
  - `planner`（plan_orchestrator.make_plan）：resp 到达后 `record_out_of_band_call`（session_id 在签名内）；
  - `title_generator`（execution_engine._generate_title）：同上（evidence 面保持不变）；
  - 缓记（有 usage 但结构性无会话归属/越波次所有权）：intent_slots、whatif_narrative、spatial_reasoning（P4 所有）、legacy 主循环两点（非带外，Pi 桥是已入账生产主路径）。

## WP2 两套账本合流 + cost_source 词表

- `pi_event_mapper.build_usage_fact_block` 加性提取 `cost.totalFromProvider`（现网 vendor 条目不带 → None；未来携带时如实升级）。
- `pi_usage_ledger.UsageLedger` 增加成本累计（`_usd_float_to_micro` 同 `_to_micro_usd` 舍入/防溢出口径；provider 报价合法 $0 入 provider 桶 = M29 对齐）；snapshot 加性键 `cost_total_micro_usd` / `cost_entries{provider,estimated,unknown}`。
- **Pi 侧 cost 来源口径（与任务书字面的偏差，经 DECISIONS.md D2 记录）**：vendor 目录价 cost 按宿主对 message 路径同一厂商目录价的既有口径记 `estimated`（usage_ledger.py:262 既有注释），不标 provider —— 任务书红线「不写假值」优先于任务书示例。
- `session_usage_summary` 合流：merged totals = host turn + oob（列聚合/有界窗口）+ pi（snake→camel 换算）；成本 = SUM(已知部分)；`cost_source` = `_cost_source_from_labels`（与 `cost_view` 同闭合：全 provider→provider / 全 estimated→estimated / 掺 unknown 或多源→mixed / 空→unknown+None）；budget 块**保持只看真实 turn**（admission 权威 g37 不变）；合流披露走 `out_of_band` / `pi_side` / coverage 更新（extra="allow" 未声明键 → 字段契约零漂移）。

## WP3 typed 投影

- `pi_rpc_client.py`：`classify_usage_recorder_diagnostic`（C25 同款纯分类：状态三值词 + reason_code 封闭词表 append_usage_missing / append_usage_rejected / incomplete_usage_refused / unknown；自由文本不出面）；`PiStderrDiagnostics` 环加逐行宿主接收时刻（UTC epoch 秒，有界同步裁剪）；`typed_projection()` 加 `usage_recorder` 块（count/status/reason_code/last_observed_at=ISO UTC 接收时刻 —— stderr 行无 vendor 时间，只记观察时间）。
- runtime 的 `vendor_diagnostics` 自动携带（路由层零改动）。

## 可见面

- `GET /chat/sessions/{id}/runtime`：`continuation.usage_summary`（合流 totals/cost/cost_source + out_of_band + pi_side；Dict 内加键零漂移）。
- `GET /chat/sessions/{id}/usage`：返回合流结果（typed 字段值变化、类型不变；新披露键经 extra="allow"）。

## WP4 测试与文档

- 新 `tests/unit/chat/test_usage_cost_closure.py`（13 用例）；既有 `test_pi_usage_ledger.py` 6 用例不新增失败。
- ADR-0329；`PI_RUNTIME_CONTRACT.md` §16 补「合流与 cost_source」。
- 验收命令：任务书 Oracle 逐条；关键子集连续两遍；ruff；api_contract 全量 + 快照 `git diff` 零改动。

## 明确不做（边界）

- 不新增 HTTP 端点 / 不改响应字段类型 / 不新增迁移 / 不新建表 / 不改 `chat_turn_runtime` 行为语义 / 不动 budget admission / 不做跨项目成本分摊 / 不合并 PR / 不等线上 CI。
