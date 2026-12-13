# PLAN — P4 工作流运行时 v6

实现顺序（每步单一改动 → 亲自验证 → LEDGER 记账）：

## 波次 A：数据层（迁移 0119 + 模型）
1. `app/models/workflow_governance.py`（新）：`WorkflowSla` / `TemplateSubscription` / `ApprovalRoleGrant`；`app/models/workflow_notifications.py`（新）：`WorkflowNotification`；`app/models/workflow_budget.py` +`usage_scope` 列；`app/models/__init__.py` 注册。
2. `migrations/versions/0119_workflow_v6_governance.py`（新，down_revision=0118）：4 新表 + `workflow_budgets.usage_scope` 加列（回填常量）；全部 additive + `_table_exists/_column_exists` 守卫；Boolean 用布尔字面量。
3. `app/core/sqlite_schema.py` `_MANAGED_WATERMARK` → 0119；`tests/unit/test_review_migration_cutover.py` 水位断言同步（:42/:56）。
4. 验证：`alembic upgrade head`（本地 PostGIS 库 + 全新 SQLite 内存）+ `alembic heads` 恰 1 + `rg 'SET .* = 1|is_latest = 1' migrations/versions/0119*` 零命中。

## 波次 B：服务层
5. `app/services/workflow_runtime/notifications.py`（新）：`record_notification(db, project_id, type, payload)`（旁路面，词表 4 态）+ `list_notifications` + `mark_read`。
6. WP2：`budgets.py` +`usage_scope` 维度（create/update/view/evaluate）+ `project_chat_cost_totals(db, project_id)`（只读 SQL：`session_source_policies.project_id` 桥 → `chat_turn_runtime` + `chat_usage_records` 列聚合，closure_cost 四态闭合）+ 读路径评估（`GET /costs` 面对非 workflow_runs 口径预算重评估）；阈值事件 +`usage_scope` 列；评估后写通知。
7. WP4：`app/services/workflow_runtime/sla.py`（新）：SLA CRUD（project/workflow 目标维度 + max_duration_ms/min_success_rate/max_queue_minutes/enabled）+ `evaluate_sla_for_run(s)`（读路径物化挂点：metrics.py 与 SLA 列表读取；last_evaluated_run_id 幂等；ok↔breached 状态机 → `sla_breached`/`sla_recovered` 通知）+ `sla_compliance_rate` 聚合。
8. WP1：`app/services/workflow_runtime/template_subscriptions.py`（新）：订阅行 CRUD + `parameter_schema_compatibility(old, new)`（templates.py 放兼容性函数）+ `fire_version_available(source_domain, source_row)`（publish/create_version 挂点调用）+ `upgrade_subscription`（图集=副本族新版本；工作流=哨兵行升级+revision；typed `template_upgrade_incompatible`）。
9. WP3：`app/services/workflow_runtime/approval_rbac.py`（新）：grant CRUD + `ensure_approval_role(db, project_id, user_id, role, *, is_owner)`（owner 超集；403 `approval_role_required`）。
10. 挂点接线：`template_sharing.py`（subscribe 落订阅行、publish 发通知）、`template_market.py`（仅订阅跟踪：subscribe/publish/create_version 挂点）、`run_costs.py`（物化后 SLA 旁路评估）、`metrics.py`（SLA 达成率 additive）。

## 波次 C：路由层
11. `workflow_templates.py`：+`GET/PUT /template-subscriptions`（清单/开关）、`POST /template-subscriptions/{id}/upgrade`、`GET/PUT /approval-roles`（RBAC 授权面）；publish/deprecate/subscribe 挂角色闸（owner 超集）。
12. `workflow_schedules.py`：+SLA CRUD 端点（`/workflow-slas`）+ SLA 评估读取 + metrics additive SLA 字段；budgets 端点 +`usage_scope`。
13. `atlas_jobs.py`：+atlas 订阅清单/开关/升级端点（templates_router）；四审批端点 RBAC 接线（owner ∨ 授权角色；无授权非属主仍 404 不泄露）。
14. `app/api/routes/workflow_notifications.py`（新）：`GET /projects/{p}/workflow-notifications`（分页 clamp + type 过滤）+ `POST …/{id}/read`；`app/main.py` +1 行 include。
15. 验证：`pytest tests/test_api_auth_required.py`（新 mutating 端点全带 `get_current_user`；allowlist 零新增）。

## 波次 D：测试（WP8）
16. `tests/unit/workflow_runtime/test_v6_subscription_tracking.py`（≥10）
17. `tests/unit/workflow_runtime/test_v6_unified_budget.py`（≥8）
18. `tests/unit/workflow_runtime/test_v6_approval_rbac.py`（≥8）
19. `tests/unit/workflow_runtime/test_v6_sla.py`（≥8）
20. `tests/unit/workflow_runtime/test_v6_notifications.py`（≥6）
21. 验证：目录累计 ≥160 + 分项下限 + 连续两遍。

## 波次 E：前端（WP6）+ 旅程（WP7）
22. `frontend/lib/workflow/governance.ts`（新）：SLA/通知/订阅/RBAC API 客户端；`costs.ts` +usage_scope。
23. `CostPanel` +usage_scope 切换（project 预算创建面）；`SlaPanel`（新，挂 MetricsPanel）；`NotificationList`（新，挂 MetricsPanel）；`atlas-market-panel.tsx` 跟踪开关 + 新版本提示；`atlas-template-panel.tsx` 审批角色可见性。
24. i18n：`workflowSchedule.json`（costs.usageScope*/sla.*/notifications.*）+ `atlasGrid.json`（market.tracking*）zh-CN/en-US 同键集（只增键）。
25. vitest ≥16 新用例（SlaPanel/NotificationList/CostPanel scope/market tracking）。
26. j75/j76 旅程 + `registry.ts` 末尾 2 行。
27. 验证：`pnpm run test:ci --maxWorkers=2` ×2、typecheck、lint、`rg ": any"` 零命中。

## 波次 F：文档（WP9）+ 派生文件 + 终验
28. ADR-0341 + 用户指南（workflow 页 + atlas 页）+ `UBIQUITOUS_LANGUAGE.md` + `CONTEXT.md`。
29. OpenAPI 快照刷新（显式闸）+ `refresh_derived_artifacts.py` 再生成 + `--check`。
30. 终验全套命令（两遍关键验证）→ ruff → build 一次 → 独立 review subagent → 修 P0/P1 → rebase → PR。

## 明确不做
跨组织共享 / OAuth 回调 Webhook / 外部告警渠道 / Workflow 执行语义改动 / 前端新依赖 / `messages.ts` 与 `eslint.config.mjs` / `playwright.config.ts` 改动 / P1-P5 占用文件。
