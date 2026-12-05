# PR: p5(goal-20261205-p5): 用量与成本闭环——宿主侧带外调用入账 + Pi/model_runtime 用量合流 + cost_source 真实来源（ADR-0329）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P5 ｜ 最新 Pi 结合（可观测）：用量与成本闭环」（并行波次 p；基线 origin/master `fdb208fb4`，2026-12-05；前置：ADR-0326 用量管道已合入 #2358）
- Baseline：`origin/master @ fdb208fb462d86362eb3743f77140c6660c576d9`（2026-12-06 执行时 fetch 实测未前移；与任务书快照比对：无漂移）
- Dedup：open PR #2360（p3 图集网格）/ #2361（p2 前端门禁）逐面核对零交集（DEDUP_MATRIX.md）；P4（#2359）已合入基线、其 `model_runtime/provider.py`/`strict_compat.py`/`app/tools/**`/`scripts/pi_doctor.py` 零触碰；P1 面（`migrations/**`、`CHANGELOG.md`、`app/api/**` 除 `session_model_views.py`）零触碰；ADR 编号取 0329（0326 已占、0327=p3、0328=p4）

## 根因与证据（Problem Evidence）

1. **宿主侧带外调用不入账**：`app/services/chat/pi_decision_assist_transport.py:248` classify 把 usage 放进返回值后无任何持久化；subagent 全量审计（7 点清单，DECISIONS.md D4）：`plan_orchestrator.make_plan`（:767，usage 直接丢弃）、`execution_engine._generate_title`（:1055，仅 TurnEvidence 日志）等。
2. **两套账本不合流**：`model_runtime/usage_ledger.session_usage_summary`（:458）只聚合 `chat_turn_runtime`；Pi 台账（`pi_usage_ledger.session_usage_projection`，cache_warm/扩展 appendUsage 事实）与带外记录都不进会话汇总；`cost_source` 长期落在 schema 默认 `"unknown"`。
3. **typed 投影缺口**：`usage_recorder_unavailable` stderr 诊断行（`usage_recorder.mjs:71/:102/:130` 三种形态）无结构化出口（ADR-0326 明确留给后续 PR）。
4. **存储硬约束（实测）**：`chat_turn_runtime.status` 有 DB 级 `ck_ctr_status` 闭词表 CheckConstraint（`db_model.py:1111-1115`，迁移 g5201 同款）——带外记录以新 status 词写该表必然 IntegrityError，且会污染 budget admission 的无过滤聚合（`session_model_service.py:233-256`）与 `_latest_receipt` 回执面。

## 改动清单（Architecture & Files）

- **WP1 带外入账**（`model_runtime/usage_ledger.py` 新带外族）：`out_of_band_turn_id`（`oob:<caller>:<sha256(session|caller|event_id)[:32]>`，幂等域 = (session, caller, event_id)——turn_id 唯一约束是全局的，缺 session 维度会让异常 provider 的跨会话同 id 响应被误判重放）、`build_out_of_band_fact`（OpenAI 兼容 usage → `MessageUsageFact` + `usage_recorded`/`usage_unknown`；usage 对象缺席 → 诚实不记）、`persist_out_of_band_record`（**只落 `chat_usage_records`**，不写 turn 行、不迁移、不新建表）、`record_out_of_band_call`（fire-and-forget、never-raise）、`out_of_band_usage_totals`（成本/计数列聚合全量准确；token 分项 200 行窗口求和，超出如实标 `tokens_truncated`）。
- **接入点 3 处**：decision_assist（classify 响应一到达即入账，先于解析 → 回落路径有账；会话归属经 `bind_out_of_band_scope` ContextVar 由 `pi_decision_wiring` 绑定，传输协议 2 参签名不变）、planner（`make_plan`）、title_generator（`_generate_title`）。缓记 4 处如实披露（DECISIONS.md D4：intent_slots/whatif_narrative 无会话归属通道、spatial_reasoning=P4 所有、legacy 主循环非带外）。
- **WP2 合流**（`session_usage_summary`）：merged totals = 宿主 turn + 带外 + Pi 台账；成本 = 已知部分合计；`cost_source` = 贡献来源标签集闭合计算（全 provider→`provider` / 全 estimated→`estimated` / 掺 unknown 或多源→`mixed` / 空→`unknown`+None）；`budget` 块保持 host-only（admission 权威 g37 不变）；披露块 `out_of_band`/`pi_side`/`coverage` 更新（extra="allow" 未声明键）。Pi 侧 cost 按 vendor 目录价口径记 `estimated`（UsageEntry 无 `totalFromProvider`——与 message 路径同一厂商目录价的既有宿主口径一致；mapper 已加性提取该标志，未来携带 `true` 时如实升级 provider；与任务书字面「标 provider」的偏差及理由见 DECISIONS.md D2）。
- **WP3 typed 投影**（`pi_rpc_client.py`）：`classify_usage_recorder_diagnostic`（C25 同款纯分类；reason_code 封闭词表 append_usage_missing/append_usage_rejected/incomplete_usage_refused/unknown）+ 环逐行宿主接收时刻 + `typed_projection()` 增 `usage_recorder` 块（自由文本不出进程）；`vendor_diagnostics` 自动携带。
- **可见面**：`GET /chat/sessions/{id}/runtime` 的 `continuation` 增加性字段 `usage_summary`（Dict 内加键，OpenAPI/字段契约快照零漂移）；`GET /chat/sessions/{id}/usage` 返回合流结果（typed 字段值变化、类型不变，本波 schema 文件零改动）。
- 新增：`tests/unit/chat/test_usage_cost_closure.py`（16 用例）、`docs/adr/0329-usage-cost-closure.md`、`planning/GOAL-20261205-P5-USAGE-COST-CLOSURE/**`
- 修改：`usage_ledger.py`、`pi_usage_ledger.py`、`pi_event_mapper.py`（+8 行）、`pi_decision_assist_transport.py`、`pi_decision_wiring.py`（+9 行）、`pi_rpc_client.py`（+90 行）、`plan_orchestrator.py`（+17 行）、`execution_engine.py`（+14 行）、`session_model_views.py`（+13 行）、`PI_RUNTIME_CONTRACT.md` §16（+36 行）、`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py`（**-1 行基线红**：F401 unused `import os`，干净 master 同报，顺带清以过 ruff 闸）

## 合流前后的 `session_usage_summary` 样例（真实运行输出）

**Before**（单 turn，无带外/Pi 条目）：

```json
{"totals": {"input": 2100, "output": 380, "cacheRead": 800, "cacheWrite": 0, "total": 3280},
 "cost_total_micro_usd": 4320, "cost_source": "estimated",
 "turns_recorded": 1}
```

**After**（同会话：宿主 turn + decision_assist 带外一次（100/20/60 cached，价格表估算 480 micro）+ Pi 台账 cache_warm 条目（1200/340/800，vendor 目录价 $0.003 = 3000 micro））：

```json
{"totals": {"input": 3400, "output": 740, "cacheRead": 1660, "cacheWrite": 0, "total": 5800},
 "cost_total_micro_usd": 7800, "cost_source": "estimated",
 "out_of_band": {"available": true, "calls": 1, "cost_total_micro_usd": 480,
  "cost_entries": {"provider": 0, "estimated": 1, "unknown": 0},
  "tokens": {"input": 100, "output": 20, "cacheRead": 60, "cacheWrite": 0, "total": 180},
  "tokens_truncated": false},
 "pi_side": {"available": true, "usage_events_counted": 1,
  "totals": {"input": 1200, "output": 340, "cache_read": 800, "cache_write": 0, "total_tokens": 2340},
  "cost_total_micro_usd": 3000, "cost_entries": {"provider": 0, "estimated": 1, "unknown": 0}}}
```

（`cost_source` 四态验证见 `test_cost_source_four_states[provider|estimated|mixed|unknown]`：provider=全报价 500/`provider`；mixed=报价 turn+估算带外 860/`mixed`；缺价=cost `None`+`unknown`。空会话恒 `unknown`+`None`。）

## 与 P4 的合并顺序说明

P4（#2359 constrained sampling）已合入基线 `fdb208fb4`，本分支从其后分叉，无未合并 P4 面。本 PR 与 open 的 #2360/#2361 零文件交集（本分支不改前端/atlas/migrations），任意顺序合并均无需重排；如 origin/master 前移，按执行协议 rebase 后复跑 api_contract 与字段快照闸再推。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/chat/test_pi_usage_ledger.py tests/unit/chat/test_usage_cost_closure.py --no-cov -q` → **22 passed**（6 既有 + 16 新增；两遍一致）：
  新增用例：`test_classify_out_of_band_usage_persisted` / `test_out_of_band_persist_idempotent_replay`（含跨会话隔离断言）/ `test_classify_parse_failure_still_recorded` / `test_classify_unavailable_no_usage_no_record` / `test_partial_usage_recorded_as_usage_unknown` / `test_merged_totals_host_oob_pi` / `test_cost_source_four_states[provider|estimated|mixed|unknown]` / `test_cost_source_unknown_without_price_table` / `test_runtime_continuation_usage_summary` / `test_pi_ledger_cost_accumulation_and_replay` / `test_usage_recorder_block_reaches_runtime_diagnostics` / `test_usage_recorder_typed_projection` / `test_usage_recorder_classifier_edges`
- `pytest tests/unit/chat/ tests/unit/test_pi_decision.py tests/unit/test_pi_decision_wiring.py tests/unit/test_pi_turn_runtime_attempts.py --no-cov -q` → **109 passed**；`pytest tests/test_g37_session_model_runtime.py --no-cov -q` → **49 passed**
- `pytest tests/unit/api_contract -q --ignore=tests/unit/api_contract/test_schemathesis.py` → **61 passed, 1 failed**：败者 `test_response_model_coverage` 列出的端点（print-layout/publications-shared/cube-window/model-authoring/map-comparison）全部非本目标产物，stash 后干净 `fdb208fb4` 同口径复测**同败**（继承基线红，回绿归属 P1；上波 #2358 PR_BODY 同款处理）；字段契约闸 `test_field_contract` **通过**，`git diff --stat -- tests/quality/snapshots` 为空（**快照零漂移**）
- `ruff check app/ tests/ main.py manage.py` → **exit 0**（含顺带清的基线 F401）
- 纪律：本地串行、`--no-cov`、不等线上 CI；worktree `../wt-20261205-p5` 独立执行

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 review subagent（独立上下文）；结论：**ACCEPT-AFTER-FIXES → 全部清偿后 ACCEPT**
- 计数：P0 ×0 / P1 ×1 / P2 ×1 / P3 ×6（详见 `planning/GOAL-20261205-P5-USAGE-COST-CLOSURE/REVIEW.md`）
- 逐条清偿：
  - `P1-1 合流段 Pi 缺价把 None 翻成 0` → Pi 分支仅当有成本事实条目（provider+estimated 计数 > 0）才并金额 + 新增断言锁定 → 套件 22 passed
  - `P2-1 persist TOCTOU` → IntegrityError 捕获视为幂等命中返回 True → 回归通过
  - `P3 ×6`：requested_model 入 usage_json / session_usage_projection 改纯读（LRU 不被读路径污染）/ 无归属日志去重 / 测试粘连行拆分 / count 窗口语义注释 / 记录项（合并以最终 HEAD 为准）→ 全部清偿，REVIEW.md 逐条对账
- 实现者自查修复（review 期间合入并获 reviewer 确认为亮点）：oob SUM 去 COALESCE（缺价不出 0）；幂等域补 session 维度（跨会话隔离断言锁定）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：API 纯加性（`continuation.usage_summary` 新键 + `/usage` extra 披露键；typed 字段与类型零变化；无路由/迁移/DB schema 变更）；`session_usage_summary` 消费方（前端 selector、budget 工具、runtime 投影）只看到值变大与新增披露键，结构不变；budget admission 权威未动。
- 回滚：revert 单 commit 即全量回退（无 flag 依赖）；带外入账失败本身 fail-open（never-raise，只留诊断日志）。
- 残余风险：带外 token 分项超 200 行窗口时如实降级为 `tokens_truncated=true`（成本/计数不受影响）；intent_slots/whatif_narrative/spatial_reasoning 仍未入账（coverage `not_included` 如实披露，见 Out of Scope）；Pi 侧目录价成本标 estimated，vendor 未来携带 `totalFromProvider` 时自动精确化。

## CHANGELOG 条目（草稿，P1 占位——本 PR 不改 CHANGELOG.md）

> - 用量与成本闭环（ADR-0329）：宿主侧带外模型调用（决策辅助/规划/标题生成）usage 入账（`chat_usage_records`，`oob:` 幂等键）；`GET /chat/sessions/{id}/usage` 与 `/runtime`（`continuation.usage_summary`）返回宿主 turn + 带外 + Pi 扩展台账的合流汇总；`cost_source` 从默认 `unknown` 变为 provider/estimated/mixed/unknown 闭合四态真实来源；usage-recorder stderr 诊断 typed 投影进 `vendor_diagnostics`。

## Out of Scope

- 预算 admission 变更（g37 权威保持）；跨项目成本分摊；新 HTTP 端点；迁移与建表；`model_runtime/provider.py`/`strict_compat.py`/`app/tools/**`/`scripts/pi_doctor.py`/矩阵 C20（P4）；`app/api/**` 其余/migrations/CHANGELOG（P1）；frontend/atlas（P2/P3）。
- 缓记接入（DECISIONS.md D4）：intent slot 抽取、what-if narrative（无会话归属通道，需调用链签名涟漪）；`spatial_reasoning` 工具（`app/tools/**` = P4 所有）；legacy 宿主引擎主循环（非带外，evidence-only 保持）。
- 线上 CI 观察与合并（本 PR 不合并、不等 CI）。

## 字段核对清单（自校验）

- [x] 标题含 `<type>(<goal-id>)` 与 ADR 编号
- [x] 来源：任务书可追溯，baseline sha + 无漂移结论，Dedup 结论
- [x] 根因与证据：4 条 `file:line` 级证据
- [x] 改动清单：新增/修改文件齐全，关键契约成文
- [x] 验证命令：可原样复制复跑，含输出摘要与两遍一致结论
- [x] Review 意见与清偿：REVIEW.md 承载，P0/P1 全清偿或有归属
- [x] 风险与回滚：兼容性结论 + 回滚方式
- [x] Out of Scope：边界成文
