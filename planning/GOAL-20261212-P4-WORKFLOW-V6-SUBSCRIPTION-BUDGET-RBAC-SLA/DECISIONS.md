# DECISIONS — P4 工作流运行时 v6

## D-1 预算口径列名 = `usage_scope`（不占用既有 `scope`）
v5 `workflow_budgets.scope ∈ {project, workflow}` 是预算**目标**维度（CHECK `ck_workflow_budget_scope`），事件已有 `scope` 字段（j72 钉扎 `scope: 'workflow'`）。本波「统一预算口径」新增第二维度列 **`usage_scope ∈ {workflow_runs, chat_sessions, all}`**（默认 `workflow_runs` = v5 语义不变，旧行零迁移语义漂移）；事件 additive `usage_scope` 键。口径语义：
- `workflow_runs`：仅已物化 `cost_scope=run` 运行成本（v5 基数不变）；
- `chat_sessions`：仅会话聊天合流口径成本（只读消费 `chat_turn_runtime` × `session_source_policies` 桥，**不改 `app/services/chat/**`**）；
- `all`：两者合计（来源拆分披露 `workflow_runs_cost / chat_sessions_cost`）。
任务书用词「scope」映射到 `usage_scope`（避免与既有列碰撞）；ADR-0341 与 OpenAPI 描述均按此披露。

## D-2 SLA 评估 = 读路径物化（不改执行引擎）
`workflow_engine.py` 非本波所有权且「不改 Workflow 执行语义」。SLA 评估挂**终态 run 的第一次读路径**（指标端点 / SLA 面板读取，v5 成本物化同款模式）：`materialize_run_costs` 后旁路 `evaluate_sla_for_run`（try/except 不阻断读路径）。幂等 = SLA 行记录 `last_evaluated_run_id`，同 run 至多评估一次。
- 口径：运行时长 = `started_at → completed_at`（终态）；排队时长仅调度 run 有证据面（`workflow_schedule_runs.triggered_at → run.started_at`），手工 run 无排队证据 → 排队判据跳过并诚实披露（`queue_evidence: none`）；成功率 = SLA 窗口内终态 run 成功率（created_at 起算）。
- 状态机：`ok → breached`（违约 → typed 事件 `sla_breached`）；`breached → ok`（恢复 → `sla_recovered`）；首评即违约也发 `sla_breached`（首评即 ok 不发事件）。
- 新表：`workflow_slas`（project/workflow 目标维度沿用 v5 budget 同款 scope 词表 + `max_duration_ms / min_success_rate / max_queue_minutes / enabled / last_state / last_evaluated_run_id / last_evaluated_at`）。

## D-3 审批 RBAC = 新授权表 + owner 超集，无 project_members 重构
全仓无 project_members 表（Project 只有 owner_id/org_id）。不新建成员体系——新增 **`approval_role_grants`** 表（`project_id × user_id × roles`，roles = submitter/reviewer/publisher 多值），授权判定 = **项目 owner 恒超集**（全部动作）∨ 授权行含所需角色。非法动作 typed 403 `detail={"code": "approval_role_required", "reason": …}`。授权管理端点挂新路由文件 `workflow_approvals.py`（`GET/PUT /projects/{id}/approval-roles`）。四个审批动作挂点：
- 图集：`atlas_jobs.py` 四端点（submit/approve/reject/publish）——`_approval_target` 属主闸改为「owner ∨（项目读权限 + 角色授权）」；atlas_jobs.py 的改动 = WP3 明确要求的审批动作 + 订阅新端点两类（DEDUP_MATRIX 披露）。
- 工作流模板：`workflow_templates.py` publish/deprecate 需 publisher 角色（owner 超集不变）；补 submit/review 动作？不——工作流模板 v5 无 submit/approve/reject 端点，本波不新增（审批状态机是图集面），角色闸覆盖既有 publish/deprecate + 订阅。

## D-4 通知总线 = 单表单路由文件
新模型 `app/models/workflow_notifications.py`（`WorkflowNotification`：id/project_id 反规范化/type CHECK 词表 {budget_threshold_exceeded, sla_breached, sla_recovered, template_version_available}/payload_json 引用式/read_at 可空/created_at）+ 新路由 `app/api/routes/workflow_notifications.py`（`GET /projects/{p}/workflow-notifications` 分页+type 过滤；`POST …/{id}/read` 已读标记）。写入点 = 三个产生面（预算评估 / SLA 评估 / 上游发布新版通知 latest 订阅方），全部旁路 try/except。`app/main.py` 恰 +1 行 include_router。

## D-5 订阅跟踪 = 统一订阅表 `template_subscriptions`（审计定稿）
实测：工作流模板**无版本族**（template_sharing.py:12 单版语义；lineage/version/is_latest 仅图集侧），订阅无独立表——工作流订阅 = `workflows` 哨兵行（`template_source_id` 溯源），图集订阅 = `atlas_templates` 新族 v1 行（溯源藏 `change_note` 字符串）。设计：
- 新表 **`template_subscriptions`**：`domain ∈ {workflow, atlas}` + `source_template_id`（上游行 id）+ `source_lineage_id`（图集 lineage / 工作流=上游 id）+ `subscriber_project_id` + `subscriber_template_id`（副本行 id）+ **`tracking ∈ {latest, pinned}`**（默认 pinned；任务书「手动固定版本不受影响」）+ `auto_upgrade ∈ {off, on}`（opt-in 自动升级草稿）+ `last_seen_version`（订阅时上游版本基线）+ created_by/created_at/updated_at。既有两条 subscribe 通路**落订阅行**（含默认 pinned），存量订阅无行 = 不跟踪（诚实降级，不回填假订阅）。
- 「上游新版本」判定：图集 = `create_template_version`（version=max+1）与 `publish_template`；工作流 = 上游行 `version` 列自增后的再 `publish_workflow_template`（对比 `last_seen_version`）。
- 事件：`template_version_available` 写 **`workflow_notifications`**（订阅方 project_id）——不另设 template_subscription_events 表（WP5 通知总线单一词表面）。
- **升级草稿**：图集 = 对订阅副本族按上游新版内容 `create_template_version`；工作流 = 哨兵行升级（graph_spec/inputs_schema 原位更新 + revision 发布）。兼容性校验先行：`parameter_schema_compatibility(old, new)`（templates.py 新函数，算法借 api_compat.diff_schema_component：removed/type-changed = breaking）+ 旧 `metadata.param_values` 对新 schema `validate_param_values`；不兼容 typed 422 `template_upgrade_incompatible`（detail 含字段级 reasons）。自动升级（auto_upgrade=on）不兼容时：升级拒绝、通知 payload 带 `upgrade_rejected` 原因码，事件仍发出。
- 手动升级端点：`POST /projects/{p}/template-subscriptions/{id}/upgrade`（typed 拒绝面）；tracking 开关：`PUT /projects/{p}/template-subscriptions/{id}`；清单：`GET /projects/{p}/template-subscriptions`。挂 workflow_templates.py（workflow 域）+ atlas_jobs.py 新端点（atlas 域清单/开关/升级）。
- `app/services/atlas_batch/template_market.py` 的改动**仅订阅跟踪**（subscribe 落订阅行 +2 行、publish/create_version 发通知各 +2 行）——与任务书 atlas_templates.py「仅订阅跟踪」同口径（订阅实际宿主文件是 template_market.py，DEDUP_MATRIX 披露）。

## D-7 迁移 0119 + 水位线上抬
新迁移 `0119_workflow_v6_governance.py`（down_revision=`0118_atlas_v5_workflow_v5`）：新表 `workflow_notifications` / `template_subscriptions` / `workflow_slas` / `approval_role_grants` + `workflow_budgets.usage_scope` 加列（回填 `workflow_runs` 常量）。Boolean 一律 `sa.true()/sa.false()` 构造参数或参数化布尔（0118 教训）。同步上抬 `app/core/sqlite_schema.py` `_MANAGED_WATERMARK` → `0119_workflow_v6_governance`。

## D-6 403 错误形状对齐多数派
`detail={"code": ..., "reason": ...}`（workflow_schedules.py 同款；atlas_jobs 用 `message` 键是少数派，不动它）。
