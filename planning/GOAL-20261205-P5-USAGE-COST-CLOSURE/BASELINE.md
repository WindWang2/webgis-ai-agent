# BASELINE — GOAL-20261205-P5-USAGE-COST-CLOSURE

- 基线：`origin/master @ fdb208fb462d86362eb3743f77140c6660c576d9`（2026-12-05 任务书快照；2026-12-06 执行时 `git fetch` 实测未前移，零漂移）
- worktree：`../wt-20261205-p5`，分支 `zcode/p5-usage-cost-closure-20261205-fdb208fb`
- vendor pin：v1.8.0（gitlink `867444aa6`，子模块目录未展开 —— 宿主侧工作不依赖 vendor 源码实读）
- open PR（开局实读）：#2360（p3 图集网格分幅）、#2361（p2 前端门禁）—— 与本目标文件所有权零交集
- 已合入的相关前序：#2358（p5 pi v1.8.0 + appendUsage 台账，ADR-0326）、#2359（p4 constrained sampling）、#2354/#2355/#2356/#2357

## 已核对事实（开局三读实测）

1. 两套账本并存：`model_runtime/usage_ledger.py`（turn 级 DB 账本，`session_usage_summary` :458）与 `pi_usage_ledger.py`（进程内 appendUsage 台账，`session_usage_projection` :134）。
2. 宿主侧带外调用未入账：`pi_decision_assist_transport.py` classify 在 :248 提取 usage 仅放进返回值；subagent A 全量审计另发现 plan_orchestrator.make_plan（usage 丢弃）、execution_engine._generate_title（仅 evidence 日志）、intent_semantic.extract_slots（丢弃）、prescriptive_advisor（丢弃）、spatial_reasoning（丢弃，`app/tools/**` = P4 所有）、execution_engine 主循环两点（legacy 路径，仅 evidence）。
3. **硬约束（subagent B 实测）**：`chat_turn_runtime.status` 有 DB 级 CheckConstraint `ck_ctr_status`（闭词表，`db_model.py:1111-1115` + 迁移 g5201 同款）→ 带外记录**不能**以新 status 词写该表；且写入会污染 budget admission（`session_model_service.py:233-256` 无 status 过滤的 cumulative/last_input）与 `_latest_receipt` 回执面、J0 journey 的 `recent_turns[-1]` 谓词。
4. **vendor UsageEntry 的 usage.cost 无 `totalFromProvider` 标志**（扩展校验器/mapper/ADR 四方交叉印证）→ Pi 侧 cost 无 provider/estimated 判据。
5. 字段契约闸（`test_field_contract.py`）快照 = 每端点响应模型**声明字段**（顶层 + 一层 $ref）→ `SessionUsageResponse` 加声明字段必漂移；`extra="allow"` 未声明键与 `continuation`（Dict）内加键零漂移（ADR-0326 `last_usage` 同款先例）。
6. 空闲 ADR 编号：master 现存最大 0326；P3 用 0327、P4 用 0328（各自 open/merged 波次），本目标取 **0329**。
