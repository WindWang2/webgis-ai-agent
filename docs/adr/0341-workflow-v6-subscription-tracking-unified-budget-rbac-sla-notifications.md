# ADR-0341：工作流运行时 v6 —— 模板订阅自动跟踪上游版本 / 统一预算口径（运行 + 会话聊天）/ 审批细粒度 RBAC / 运行 SLA 监控与通知事件总线

- Status: 已实现
- Date: 2026-12-13
- Baseline: origin/master `55aff956c`（2026-12-12）
- Predecessors: ADR-0338（v5 共享/审批/成本预算的**明示后续**）、ADR-0331（调度/历史）、ADR-0329/0337（用量合流口径）
- Wave: GOAL-20261212-P4-WORKFLOW-V6-SUBSCRIPTION-BUDGET-RBAC-SLA

## Context

ADR-0338 的 Out of Scope 明示四项后续：①订阅侧自动跟踪上游版本（v5 订阅 =
副本行溯源列，上游发布**不通知**订阅方——诚实边界 D-8）；②预算基数不含
会话聊天用量（合流口径 ADR-0329 在工作流预算外）；③审批评审面 = 认证用户
+ 项目读权限（无细粒度角色）；④不做 SLA 告警。本波按任务书补齐四域 +
统一通知流。

## Decision

### WP1 模板订阅自动跟踪

1. **跟踪登记表** `template_subscriptions`（迁移 0119）：v5 订阅无独立行
   （工作流 = `workflows.template_source_id` 哨兵溯源；图集 =
   `change_note: "subscribed:..."` 字符串）。新表补跟踪维度：
   `domain ∈ (workflow, atlas)` × `source_template_id/source_lineage_id` ×
   `subscriber_project_id/subscriber_template_id` × **`tracking ∈ (latest,
   pinned)`**（默认 pinned = 任务书「手动固定版本不受影响」）×
   `auto_upgrade`（opt-in 自动升级草稿）× `last_seen_version`（事件判定
   基线）；`(domain, subscriber_template_id)` 唯一。既有两条 subscribe
   通路（`template_sharing.subscribe_workflow_template` /
   `template_market.subscribe_template`）落库后登记（旁路面）；**存量订阅
   不回填假订阅行**（诚实降级 = 不跟踪）。
2. **「上游新版本」判定**：图集 = `create_template_version`（族内
   version+1）与 `publish_template`；工作流 = 上游行 `version` 列推进后的
   再发布（v5 工作流模板单行单版语义，`template_sharing.py` 红线保留）。
   发射面 = `template_subscriptions.fire_version_available`（两域挂点各
   +2 行，发布/建版主路径零语义变化）。
3. **typed 事件** `template_version_available`：写**通知总线**（WP5，
   不另设订阅事件表）。幂等：`last_seen_version >= new_version` 跳过
   （同版本重发布不重复通知）；通知即基线推进记录。
4. **升级草稿**：手动 `POST /projects/{p}/template-subscriptions/{id}/upgrade`
   + opt-in 自动（`auto_upgrade=on`，通知 payload 携带结果块）。工作流 =
   订阅哨兵行原位更新（graph_spec/inputs_schema 深拷贝 + revision 发布，
   param_values metadata 保留）；图集 = 订阅副本族追加新版本行
   （is_latest 同事务翻转，version = 族内 max+1）。
5. **升级兼容性判定**：`templates.parameter_schema_compatibility(old, new)`
   —— breaking 词表四态：`field_removed` / `type_changed` /
   `enum_narrowed` / `required_added`（新增可选字段兼容）；工作流侧另跑
   旧 `param_values` 对新 schema 的 `validate_param_values`。不兼容 →
   typed 422 **`template_upgrade_incompatible`**（detail 含字段级原因）；
   自动升级不兼容时**拒绝升级但事件仍发出**（payload
   `auto_upgrade.status="rejected"` + reasons 披露）。

### WP2 统一预算口径

6. **口径维度列名 = `usage_scope`**（非任务书字面的 "scope"——v5
   `workflow_budgets.scope ∈ (project, workflow)` 是预算**目标**维度且被
   CHECK/j72 旅程钉扎，冲突不可复用；两维正交披露于 ADR 与 OpenAPI）：
   `workflow_runs`（默认 = v5 基数：已物化 `cost_scope=run` 运行成本，
   旧行语义零漂移）/ `chat_sessions`（仅会话聊天合流口径）/ `all`（合计 +
   `usage_breakdown_json` 来源拆分）。`chat_sessions/all` 仅 `scope=project`
   承载（聊天用量无 workflow 归属面，typed 422
   `BUDGET_USAGE_SCOPE_REQUIRES_PROJECT`）。
7. **chat 聚合 = 只读消费**：`budgets.project_chat_cost_totals`——
   `session_source_policies.project_id` 桥 → `chat_turn_runtime` +
   `chat_usage_records`（带外）列聚合，`closure_cost` 四态闭合。**不改
   `app/services/chat/**`**（P5 所有权红线）；无桥会话不计入（与
   `project_usage_summary` 同一桥口径，不产假数）。
8. **评估触发面**（review P2-5 收敛）：`workflow_runs` 口径 = v5 run
   物化链（`evaluate_for_run`，只评估 `usage_scope='workflow_runs'` 的
   预算）；`chat_sessions/all` 口径**仅走读路径评估**
   （`evaluate_usage_budgets`，成本面板 GET /costs 旁路触发——聊天用量
   在 run 物化链之外累积，且每 run 物化叠加事件会放大告警面）。合成
   触发键 `run_id="chat:YYYY-MM-DD"` 借 (budget_id, run_id) 唯一索引 =
   每预算**每日**至多一次事件（诚实披露于事件形状）。调度暂停判定
   （review P1-4）只消费 `workflow_runs/all` 口径预算的暂停位——纯 chat
   口径与调度无因果面（`scheduling_paused_*` 过滤 + 模块头一致）。
9. **阈值事件 additive**：`workflow_budget_events` 加列
   `usage_scope` + `usage_breakdown_json`（来源拆分：工作流 / 会话）；
   事件落账同时写通知（WP5）。

### WP3 审批细粒度 RBAC

10. **授权结构** = 新表 `approval_role_grants`（`(project_id, user_id)`
    唯一 × `roles` 逗号分隔多值 ⊆ {submitter, reviewer, publisher}）。
    全仓无 project_members 体系（Project 仅 owner_id/org_id），不重构
    成员模型——授权表是**新增授权面**。
11. **owner 超集语义分层**（v5 零回归）：
    - 图集审批四动作（submit/approve/reject/publish）：超集 = job 归属
      （`get_for_owner` creator/owner_token）；**加宽**：非属主项目成员凭
      授权行可达（`_approval_target` 非属主分支，无授权仍 404 不泄露）。
    - 工作流模板 publish/deprecate：超集 = v5 写权限 ∨ **publisher 授权
      行**（review P1-1：授权行成员凭角色获得真实发布能力——服务层
      `_publish_ownership` 接受第三归属证明，无死路）。
    - 图集模板 publish/deprecate：超集 = **v5 归属面不变**
      （`_owned_row`：creator ∨ 项目写权限；该服务非本波所有权）——
      有授权行但缺角色的成员 typed 403；**有 publisher 授权但无 v5
      归属的成员保持 404**（服务面本波不变，避免放行后死路 404；授权
      发布能力本波仅工作流域实装）。
    - 非超集用户：有任一授权行 → 角色判定（缺角色 → typed 403
      **`approval_role_required`**，detail.reason 列缺失角色）；无授权行
      → 404（不区分存在性与权限，v5 纪律）。
12. **动作 × 角色映射**（`approval_rbac.ACTION_ROLES`）：submit→submitter；
    approve/reject→reviewer；publish/deprecate→publisher。授权管理面 =
    `GET/PUT /projects/{p}/approval-roles`（读 = 项目读权限；写 = 项目
    写权限；roles=[] 收回 = 删行幂等）。审计 = 表行 granted_by/
    created_by 披露（不另设授权事件表）。

### WP4 运行 SLA 监控

13. **声明** = 新表 `workflow_slas`：project/workflow 目标维度（与
    `workflow_budgets.scope` 同词表）× 三项判据（均可空 = 不判，至少一
    项）：`max_duration_ms`（运行时长 = started_at→completed_at）/
    `min_success_rate` ∈ (0,1]（窗口终态成功率）/ `max_queue_minutes`
    （排队时长）。CRUD =
    `/projects/{p}/workflows/workflow-slas[/{id}]`。
14. **评估 = 读路径物化**（**不改执行引擎**——`workflow_engine.py` 非本波
    所有权且「不改 Workflow 执行语义」红线；v5 成本归集同款模式）：
    指标端点 / 成本面读取终态 run 后旁路 `evaluate_slas_for_run`（失败
    rollback + 告警不阻断读路径）。幂等位 `last_evaluated_run_id` =
    每 run 至多评估一次。
15. **排队证据诚实披露**：仅调度 run 有证据面
    （`workflow_schedule_runs.triggered_at → run.started_at`）；手工 run
    无排队证据 → 排队判据**跳过不视为违约**（不造数，`queue_evidence:
    none` 口径写入 ADR 与测试钉扎）。
16. **状态机与事件**：`NULL/ok → breached` 发 typed
    **`sla_breached`**（首评即违约也发——首评违约是真实的第一次违约证
    据）；`breached → ok` 发 **`sla_recovered`**；首评 ok 不发（无先前
    违约证据）。事件 = 通知总线（WP5）。
17. **达成率**：`sla_compliance`（指标端点 additive 字段
    `sla_compliance_rate/sla_evaluated_runs/sla_count/sla_breach_reasons`
    + 独立端点 `/workflows/workflow-sla-compliance`）——窗口内终态 run
    判据重放（**不消费状态机位**：达成率是窗口聚合证据）；无 SLA 或无
    样本 → `rate=None` 诚实降级。

### WP5 通知事件总线

18. **单表单词表**：`workflow_notifications`（迁移 0119）——
    `project_id` 反规范化（来源对象删除后通知仍列账，append-only 先例
    `workflow_budget_events`）× `type` CHECK 四态
    {budget_threshold_exceeded, sla_breached, sla_recovered,
    template_version_available} × `payload_json` 引用式证据指针 ×
    `read_at/read_by` 已读位。三个写入面 = 预算评估 / SLA 评估 / 上游
    发布（全走 `notifications.record_notification` SAVEPOINT 旁路面——
    通知失败只回滚通知行，**绝不阻断主路径**）。
19. **读取面**：`GET /projects/{p}/workflow-notifications`（分页 clamp
    ≤100 + type 过滤 + unread_only）+ `POST …/{id}/read`（幂等；跨项目
    id 404 不泄露）。新路由文件 `workflow_notifications.py`，
    `app/main.py` 恰 +1 行 include_router。

### WP6-WP8 前端 / 旅程 / 测试

20. **前端**（零新依赖；`messages.ts` 零改动——键进既有命名空间）：
    `CostPanel` 口径切换（chat_sessions/all → 项目级预算承载，
    workflow_runs 保持 workflow 作用域）；`SlaPanel`（清单 + 状态机位 +
    达成率**原生 SVG 环** role=img + aria-label；内联创建键盘可达）挂
    MetricsPanel；`NotificationList`（类型过滤 + 已读标记 + 载荷摘要）
    挂 MetricsPanel；`AtlasMarketPanel` 跟踪 / 固定开关 + 可用新版本
    徽标 + 升级草稿按钮；i18n zh-CN/en-US 同键集（workflowSchedule.
    costs/sla/notifications + atlasGrid.market 只增键）。
21. **旅程**：j75（订阅跟踪开关 → 上游发新版 → 可用徽标 → 兼容升级草稿
    → 不兼容 typed 拒绝 API 腿）与 j76（创建 SLA → 达成率环 →
    sla_breached 通知 → 已读 → recovered 在账 → 预算口径切换 payload
    API 腿）；registry 末尾 2 行。
22. **测试**：workflow_runtime 新增 61 例（订阅 14 / 预算 12 / RBAC 12 /
    SLA 14 / 通知 9），目录累计 719+；前端 vitest 新增 16 例
    （SlaPanel 6 / NotificationList 5 / CostPanel 口径 2 / 市场跟踪 3）。

## Consequences

- **边界内**：不做跨组织共享（org 域止于单组织，v5 红线）；不做 OAuth
  回调型 Webhook；不做外部告警渠道集成（通知 = 应用内清单，轮询读面）；
  不改 Workflow 执行语义（SLA/预算评估全在读路径旁路）；工作流模板保持
  单行单版（「上游新版本」= 行 version 推进后的再发布，无版本族）。
- **兼容性**：全部 additive——迁移 0119 四新表 + 三加列（Boolean 列仅
  新表 create_table，`server_default=sa.false()/sa.true()` 构造参数，
  0118 整数字面量教训零复犯）；水位线上抬 0119 + cutover 断言同步；
  既有响应仅加性键（budget view/event + usage_scope、metrics + SLA 四
  字段、订阅/SLA/通知全为新端点）。新 mutating 端点从第一版带
  `get_current_user`，PUBLIC_MUTATING_ALLOWLIST 零新增；OpenAPI 快照 /
  scope 矩阵 / api-docs 刷新（BREAKING=0）。
- **有意语义变更点**：①模板 publish/deprecate 对「v5 只读成员 + 有授权
  行但缺 publisher 角色」从（从未可达 / 项目写权限放行）收紧为 typed
  403——RBAC 授权面使然，owner/写权限超集零变化（v5 用例全过钉扎）；
  ②图集审批对**非属主授权成员**从 404 加宽为按角色可达——WP3 任务面。
- **任务书词差披露**：「budget 的 scope 可选 workflow_runs/chat_sessions/
  all」落为列名 **`usage_scope`**（v5 `scope` = 目标维度，词表冲突不可
  复用）；「阈值事件带 scope 字段」= 事件既有 `scope`（目标）+ 新增
  `usage_scope`（口径）+ `usage_breakdown_json`（拆分），三字段并存。
- **平行波披露**：`template_market.py` 实际是 v5 订阅/发布宿主（任务书写
  的 `atlas_templates.py` 是 CRUD 基座、无订阅函数）——按「仅订阅跟踪」
  口径作用于实际宿主（subscribe 落行 + publish/create_version 发通知各
  2 行）；`atlas_jobs.py` 除订阅新端点外含 WP3 审批四端点角色闸（任务书
  WP3 明确要求的宿主文件）；`app/main.py` 恰 +1 行 include。

## Out of Scope

- 跨组织共享 / OAuth 回调型 Webhook / 外部告警渠道（邮件 / IM）集成。
- 通知推送通道（WebSocket/SSE 实时面）——本波通知为轮询读面。
- 工作流模板版本族（lineage/version 多行语义）——升级以行 version
  推进为信号，单版红线不动。
- 授权变更审计事件表（granted_by 列披露为准）。
- 预算口径的调度暂停联动扩展（chat_sessions 口径的 pause_scheduling
  位不参与调度暂停判定——P1-4 过滤；UI 对 chat 口径禁用暂停位并披露）。
- 读路径评估的授权取舍披露（review P3-9）：`chat_sessions/all` 口径的
  预算评估由项目**读权限**即可触发（成本面板读取面）——事件/通知写入
  面仍以预算配置时的写授权为前提。
- SLA 达成率分母 = SLA 覆盖域 runs（review P3-10：workflow 域 SLA 不被
  未覆盖 workflow 的 run 抬升）；跨域窗口成功率按 (scope, workflow_id)
  域缓存（P1-3）。
