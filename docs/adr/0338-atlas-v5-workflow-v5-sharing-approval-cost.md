# ADR-0338：图集出版工作台 v5（模板版本化 / 跨项目共享 / 审批流 / QA 报告对比）+ 工作流运行时 v5（运行成本归集 / 预算阈值事件 / 重导入幂等 / 跨项目模板共享）

**Date:** 2026-12-12
**Status:** 已实现
**Branch:** `zcode/p4-atlas-v5-workflow-v5-sharing-approval-cost-20261210-19c9039c`
**Baselines:** ADR-0336（图集 v4 / 工作流 v4）· ADR-0334（工作流运行时 v3）· ADR-0329/0337（用量与成本口径）· ADR-0139（OAuth scopes 与端点权限矩阵）· `origin/master` `6c8d87af5`

## Context

ADR-0336 交付的图集 v4 与工作流 v4 明示两块后续：模板「创建者私有单版、
不做跨项目共享市场」与 portable overwrite 复导入复制调度 / 钩子（P2-1
披露）。本波补齐「可共享、可审批、可比对、可计费、可幂等迁移」五块：

1. 图集模板无版本（单版）；2. 无跨项目共享与市场；3. 图集产物无发布
审批语义；4. QA 报告只有单份产品（无双版对比）；5. WorkflowRun 无成本
归集面（ADR-0329 账本只到会话 / 项目维度）；6. 无预算阈值事件；7.
overwrite 重导入复制调度 / Webhook 钩子（每次新凭证）。

## Decision

### 图集 v5

1. **模板版本化（WP1）**：`atlas_templates` 加列 `lineage_id` / `version`
   / `change_note` / `is_latest`（迁移 `0118`，additive 幂等；旧行回填
   `lineage_id=id, version=1, is_latest=1`——单版语义无损升级）。版本族
   = 同 `lineage_id` 行集合，唯一约束 `(lineage_id, version)`；新版本 =
   `POST /atlas/templates/{id}/versions`（族内 max+1 新行，继承最新版
   元数据可覆盖；族上界 64 版）；**旧版本只读**：非 is_latest 行拒绝
   改删（`atlas_template_version_read_only` 409——证据保留语义）。
   实例化可指定版本：apply 请求加可选 `template_version`（缺省最新；
   版本缺席 typed 404）。归属判定以「族内任一可及行」为准（owner OR
   链 + 项目写权限协作面）。
2. **跨项目模板共享（WP2）**：`visibility ∈ (private, project, org)` ×
   `status ∈ (draft, published, deprecated)`（词表沿
   `CompositionTemplateAsset` 先例；deprecated 为末态不可复活，请新建
   版本）。发布动作 draft→published（visibility 必须 project/org；
   org 域需要项目挂 `org_id`）；弃用动作对**整族**生效。市场 =
   `GET /atlas/templates/marketplace?project_id=`（订阅方项目视角：
   project 域 = 同项目；org 域 = 同组织；只列 published 的每族最新
   版）。订阅 = `POST /atlas/templates/{id}/subscribe`（复制为订阅
   项目内私有新族 v1，`change_note` 带 `subscribed:<src>:v<n>` 溯源；
   发布方后续版本不自动传播——诚实边界）。
3. **审批流（WP3）**：新表 `atlas_approvals`（一 job 一行，job_id 唯一；
   job = 统一 durable 表行，只存指针——D-6）+ `atlas_approval_events`
   （append-only 审计）。状态机 `draft → review → approved → published`，
   四动作 submit / approve / reject（review→draft 带 reason）/
   publish；**闭集合转移表**，非法转移 typed 409
   `atlas_approval_invalid_transition`；转移与事件同事务一次 commit。
   **发布门禁** = QA 第 1–8 门全 applicable 且 True（`result_summary.qa`
   落账面；`page_count_match` 缺席由 expected/rendered 复算；证据不全
   → 422 `atlas_approval_publish_gate_failed` 列缺席门）——门禁失败是
   422（证据面）非 409（转移面），语义分离。actor 全程入事件账。
4. **QA 报告对比（WP4）**：`qa_report_diff(old, new)` 纯函数
   （plan_diff / compare.diff_runs 同风格：typed pydantic、列表按键
   排序、同输入 `model_dump()` 逐字节相等）。三维：门结果（`qa.gates`
   按 field 配对）、预检（`preflight.checks` 按 id 配对 + ok 变化）、
   图幅集合（`pages` 按 page_id 配对 added/removed/页码变化）+ 总览
   （passed / violations code 增删）。端点 `GET
   /atlas/jobs/{job_id}/qa-report-diff?peer_job_id=`（双侧属主 404 /
   自比 422 / 无 QA 落账 409，与 plan-diff 同纪律）。前端并排表格 +
   JSON 导出（客户端 Blob）。

### 工作流 v5

5. **运行成本归集（WP5）**：`workflow_runtime/run_costs.py`——**三级
   归因**（诚实优先级，`cost_scope` 披露）：① `run`：
   `chat_turn_runtime.run_id` 精确切片（同一条 ADR-0329 台账）；②
   `session`：run 带 session_id 时会话级摊派（合流汇总同源列聚合，
   披露为非 run 独占）；③ `none`：无记录 → cost=None 不造数。金额
   micro-USD 整数；`cost_source` 四态闭合（全 provider→provider；全
   estimated→estimated；掺 unknown/多源→mixed；空/全 unknown→unknown
   且金额 None）。**物化点 = 终态 run 的第一次读路径**（指标 / 对比 /
   成本端点，幂等写入 `cost_perf_summary["cost"]`）——不改执行引擎
   （`workflow_engine.py` 非本波所有权，DECISIONS D-3）。指标端点
   additive 成本列（窗口 + hour/day 桶序列）；运行对比 additive 成本
   差异块（cost_a / cost_b / delta）；`GET …/{workflow_id}/costs` =
   成本面板后端（合计 + 序列 + 预算进度 + 事件）。
6. **预算阈值事件（WP6）**：新表 `workflow_budgets`（project/workflow
   作用域 × `threshold_micro_usd>0` × `pause_scheduling` opt-in）+
   `workflow_budget_events`（typed 事件，词表单一
   `budget_threshold_exceeded`；`(budget_id, run_id)` 唯一 = 每 run 至
   多一次；`project_id` 反规范化——预算删除后事件仍可列账）。
   **预算基数 = 已物化且精确归属（`cost_scope=run`）的运行成本合计**
   （不含未物化 run、非 run 消耗与 session 摊派块——摊派会把同一会话
   成本按 run 数重复计入基数，如纯会话聊天用量，诚实披露）。物化联动
   评估：基数 ≥ 阈值 → 入账事件（幂等；批量物化面按作用域去重评估，
   单次 commit）；调度暂停 = tick 认领阶段读**实时判定集合**（启用 +
   opt-in + 事件在账）→ 到期时刻落账 `status=skipped,
   error_code=budget_paused` 不触发（misfire-skip 同面诚实披露）；
   禁用 / 删除 / 关闭暂停位即实时解除；**调高阈值不解除**——暂停判据 =
   事件在账（append-only 证据不随阈值调整撤销，恢复调度请停用/删除
   预算）。
7. **重导入幂等（WP7）**：`portable.import_bundle` 的 overwrite 策略
   下，调度 / 钩子按**稳定身份 upsert**（v4 的 P2-1 披露语义变更）：
   调度身份 = `(workflow, kind, expr, timezone, misfire)`，钩子身份 =
   `(workflow, algo)`；命中原位更新（调度 inputs/enabled，**不动
   next_run_at/last_run_* 运行时状态**；钩子仅对齐 enabled，**token/
   secret 摘要保留不迁移**——红线不变）；未命中新建；同一导入内认领
   式匹配（claimed 集合防重复认领）。回执 additive `updated` 键。
   **往返两次导入结果一致**（行身份 / 定义 / 运行时状态逐字节稳定，
   测试钉扎）。定义变化（如 expr 改）= 新行（改表达式 = 新调度定义，
   诚实语义）。skip/rename 策略语义不变。
8. **跨项目模板共享（WP8）**：与图集模板同口径——`workflows` 表加列
   `template_visibility` / `template_status` / `template_published_at`
   / `template_source_id`（仅哨兵行消费，普通工作流行恒 private/draft
   语义空转）。路由 `GET …/workflow-template-market`、
   `POST …/workflow-templates/{id}/publish|deprecate|subscribe`；订阅
   = 复制为订阅项目私有哨兵行（图逐字节复制 + revision 发布，溯源
   `template_source_id`）；实例化走既有 `instantiate_template` 本地
   通路，零新语义。

### 前端、旅程与文档

9. **前端面板（WP9）**：`AtlasMarketPanel`（发布可见域选择 / 弃用 /
   版本族清单与版本选择 / 订阅）、`AtlasApprovalPanel`（状态徽标 +
   四动作按状态启闭 + 事件时间线）、`QaReportDiffView`（并排门表格 /
   预检 / 图幅集合 + JSON 导出）挂 `AtlasJobExtrasPanel`；
   `CostPanel`（成本合计与来源 / 预算进度条 role=progressbar / 阈值
   事件 / 预算创建与 opt-in 暂停 / 停用即解除）挂 `MetricsPanel`。
   全部原生 button/select（键盘可达）+ aria-live 播报；i18n zh-CN/
   en-US 键集一致（atlasGrid.market/approvals/qaDiff + workflowSchedule.costs）。
10. **旅程（WP10）**：j71（发布到组织 → 市场加载 → 版本选择订阅 →
    提交评审 → 批准 → 发布 → QA 对比导出）与 j72（成本归集视图 →
    预算创建与阈值事件 → 重导入幂等 API 腿：两次导入第二次零新增、
    凭证不重建）；registry 末尾追加 2 行。
11. **文档（WP11）**：本 ADR；用户指南图集页与工作流页；
    `UBIQUITOUS_LANGUAGE.md` 补「模板市场 / 审批流 / 运行成本 / 预算
    阈值」；CONTEXT.md 相应条目。

## Consequences

- **边界内**：不做跨组织共享（org 域止于单组织）；不做 SLA 告警；
  不做 OAuth 回调型 Webhook；不改 Workflow 执行语义（成本归集在
  读路径物化，引擎零改动）；不做发布方版本升级的订阅侧自动传播。
- **兼容性**：全部 additive——迁移 0118 新表 + 加列（旧行回填常量），
  `alembic heads` 恰 1；既有响应仅加性键（template view 加 v5 字段、
  compare 加 cost 块、metrics 加成本列、portable 回执加 updated）。
  新 mutating 端点全部从第一版带 auth-enforcing Depends
  （`get_current_user`），PUBLIC_MUTATING_ALLOWLIST 零新增；OpenAPI /
  字段契约快照 / scope 矩阵刷新（BREAKING=0）。
- **测试**：atlas_batch 新增 28 例（版本化 6 / 市场 9 / 审批 8 / QA
  对比 5）；workflow_runtime 新增 29 例（成本 7 / 预算 7 / 幂等 8 /
  共享 7）；前端 vitest 新增 24 例；旅程 j71 / j72（mock 档）。
- **有意语义变更点**：portable overwrite 的调度 / 钩子段从「无条件
  新建」改为「稳定身份 upsert」——ADR-0336 P2-1 披露的后续项按任务书
  实装，非回归（v4 既有用例因身份不同不受影响，往返测试为新钉扎面）。

## Out of Scope

- 跨组织共享 / 订阅侧自动跟踪上游版本 / SLA 告警。
- 预算的会话聊天用量归集（预算基数只认运行成本，ADR-0329 会话面
  不在本波预算口径内）。
- 审批的细粒度 RBAC（评审面 = 项目读权限 + 认证用户；组织级角色
  沿 ProjectService 既有判定）。
- QA 报告 diff 的 PDF 导出（JSON 导出先行；PDF 走 qa_report 既有
  WeasyPrint 域，缺席 typed 409 语义不变）。
