# PLAN — GOAL-20261210-P4 图集 v5 + 工作流 v5(设计基线,随审计修正)

## 迁移(单一 0118,additive 幂等)
- `0118_atlas_v5_workflow_v5.py`(down_revision=0117_atlas_templates):
  1. `atlas_templates` 加列:`lineage_id`(String36,模板版本族)、`version`(Int≥1)、`change_note`(Text)、`is_latest`(Bool)、`visibility`(String16: private|project|org,默认 private)、`status`(String16: draft|published|deprecated,默认 draft)、`published_at`/`deprecated_at`(DateTime)。唯一索引 (lineage_id, version);旧行回填 lineage_id=id, version=1, is_latest=1。
  2. 新表 `atlas_approvals`(job 审批态:id String36 PK、job_id(BigInteger,index)、approval_status(draft|review|approved|published,默认 draft)、submitted_by/at、reviewed_by/at、published_by/at、rejected_by/at/reason、project_id、session_id、owner_token)。
  3. 新表 `atlas_approval_events`(审计事件:id、approval_id(index)、action(submit|approve|reject|publish)、actor、from_status、to_status、detail、created_at)。
  4. 新表 `workflow_budgets`(id String255 PK、scope(project|workflow)、project_id、workflow_id、threshold_micro_usd BigInteger、pause_scheduling Bool opt-in、enabled、created_by、created_at/updated_at;CHECK 词表)。
  5. 新表 `workflow_budget_events`(typed 事件:id、budget_id、event=budget_threshold_exceeded、run_id、cost_micro_usd、threshold_micro_usd、cost_source、scope、created_at;(budget_id, run_id) 唯一 = 每 run 至多触发一次)。
  6. `workflows` 加列(仅模板行语义):`template_visibility`(String16 private|project|org,默认 private)、`template_status`(String16 draft|published|deprecated,默认 draft)、`template_published_at`、`template_source_id`(订阅溯源)。

## 服务层(全部在我所有权目录)
- `atlas_batch/template_versions.py`:create_version(族内 version+1,旧版只读)、resolve_version(lineage+version)、publish/deprecate、marketplace 列表(org/project scope)、subscribe(复制为私有 v1 + provenance)。旧版只读 = 非 is_latest 行拒绝改删(typed 409)。
- `atlas_batch/approvals.py`:状态机 submit/approve/reject/publish + 事件入账;非法转移 typed 409(`atlas_approval_invalid_transition`);publish 门禁 = QA 1–8 全 applicable 门 True(读 result_summary.qa)。
- `atlas_batch/qa_report_diff.py`:`qa_report_diff(old, new)` 纯函数——gates(按 field 配对: value/applicable 变化)、preflight(ok 与 checks 按 name/id 配对)、pages(图幅集合 added/removed)、summary(passed 变化)。
- `workflow_runtime/run_costs.py`:run 成本归集(ADR-0329 口径;session 优先/project 兜底;cost_source 四态闭合;物化进 run.cost_perf_summary,幂等)。
- `workflow_runtime/budgets.py`:预算 CRUD+检查;超阈值 → workflow_budget_events 行 + 调度 opt-in 暂停(schedules tick 查询侧过滤,skipped 披露 error_code=budget_paused)。
- `portable.py` WP7:overwrite 策略下调度/钩子按稳定标识 upsert(调度=(workflow,kind,expr,timezone,misfire) 认领式匹配,钩子=(workflow,algo);命中→原位更新(inputs/enabled;钩子保留凭证与摘要),未命中→新建;回执加 `updated` 键;两次导入逐字节一致)。
- `workflow_runtime/template_sharing.py` 或并入 templates.py:发布/弃用/跨项目列表/订阅实例化(org 同域校验)。

## 路由(全部挂既有文件,不动 main.py)
- `atlas_jobs.py`(避开 P1 的 2 个守卫段):
  - POST /atlas/templates/{id}/versions;POST /atlas/templates/{id}/publish;POST /atlas/templates/{id}/deprecate
  - GET /atlas/marketplace;POST /atlas/marketplace/{id}/subscribe
  - apply 请求加可选 template_version
  - POST /atlas/jobs/{id}/approvals/submit|approve|reject|publish;GET /atlas/jobs/{id}/approvals
  - GET /atlas/jobs/{id}/qa-report-diff?peer_job_id=
- `workflow_templates.py`:POST /projects/{p}/workflow-templates/{id}/publish|deprecate;GET /projects/{p}/workflow-template-market;POST .../subscribe(实例化到订阅方项目)
- `workflow_compare.py`:GET .../runs/costs(时间序列+成本列);compare 响应加性 cost 差异块
- `workflow_budgets.py` 新路由文件 → 需 main.py 注册(或挂 workflow_schedules.py;倾向新文件+main.py 两行——main.py 注册为既有惯例,各行 PR 都这么加过,不视为越界,在 DECISIONS 披露)

## 前端
- `components/atlas/TemplateMarketPanel.tsx`(市场/发布/订阅/版本选择)、`ApprovalTimeline.tsx`(状态时间线+四动作)、`QaReportDiffView.tsx`(并排)
- `components/workflow/CostPanel.tsx`(成本列+预算进度+阈值事件)
- `lib/atlas/api.ts` / `lib/workflow/api.ts` 扩展 fetch 函数;messages zh-CN/en-US atlasGrid.json + workflow*.json 新键;vitest ≥18

## 旅程
- j71:市场(发布→另一项目订阅→版本选择→提交评审→批准→发布)
- j72:成本归集→预算阈值事件→重导入幂等
- registry.ts 末尾追加 2 行

## 已知风险
- auth 测试基线红(P1 所辖 3 路由)→ DECISIONS D-1
- usage 台账为 async 面,run 成本归集需 sync Session 侧等价聚合(只读列聚合)→ 等审计报告定稿
