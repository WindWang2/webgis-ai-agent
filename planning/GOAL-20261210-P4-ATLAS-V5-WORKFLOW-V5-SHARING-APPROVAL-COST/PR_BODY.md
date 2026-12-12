# p4: 图集 v5（模板版本化 / 跨项目共享 / 审批流 / QA 报告对比）+ 工作流 v5（运行成本归集 / 预算阈值事件 / 重导入幂等 / 跨项目模板）（ADR-0338）

## 概要（What & Why）

在图集出版工作台 v4 与工作流运行时 v4（ADR-0336）之上补齐「可共享、可审批、可比对、可计费、可幂等迁移」五块能力：

**图集 v5**
- **WP1 模板版本化**：`atlas_templates` 加 `lineage_id`/`version`/`change_note`/`is_latest`（迁移 0118 additive 幂等，旧行回填 `lineage_id=id, version=1`）；新版本 = 族内追加行（旧版只读，改删 typed 409）；apply 可指定 `template_version`。
- **WP2 跨项目模板共享**：`visibility ∈ (private, project, org)` × `status ∈ (draft, published, deprecated)`（词表沿 CompositionTemplateAsset 先例）；发布/弃用/市场列表（project 域 = 同项目、org 域 = 同组织）/订阅（复制为订阅项目私有新族 v1，change_note 带溯源）。
- **WP3 审批流**：新表 `atlas_approvals` + `atlas_approval_events`（append-only 审计）；状态机 `draft → review → approved → published`，闭集合转移表（非法转移 typed 409）；发布门禁 = QA 第 1–8 门全 applicable 且 True（证据不全 422 列缺席门）。
- **WP4 QA 报告对比**：`qa_report_diff(old, new)` 纯函数（门结果 / 预检 / 图幅集合三维 + passed/violations 总览；同输入逐字节相等）+ `GET /atlas/jobs/{id}/qa-report-diff` + 前端并排视图与 JSON 导出。

**工作流 v5**
- **WP5 运行成本归集**：`workflow_runtime/run_costs.py` 三级归因（`cost_scope ∈ run/session/none`；`chat_turn_runtime.run_id` 精确切片优先）；`cost_source` 四态闭合（ADR-0329）；物化点 = 终态 run 的第一次读路径（幂等写 `cost_perf_summary["cost"]`，**执行引擎零改动**）；metrics/compare additive 成本列与时间序列；`GET …/{workflow_id}/costs` 成本面板后端。
- **WP6 预算阈值事件**：新表 `workflow_budgets`（project/workflow 作用域 × micro-USD 阈值 × opt-in `pause_scheduling`）+ `workflow_budget_events`（typed `budget_threshold_exceeded`；`(budget_id, run_id)` 唯一幂等；`project_id` 反规范化——预算删除事件仍在账）；基数 = 已物化且精确归属（`cost_scope=run`）的运行成本合计；tick 认领阶段读实时暂停集合 → 到期调度落账 `skipped/budget_paused` 不触发；禁用/删除/关闭暂停位即实时解除（调高阈值不解除——事件在账即判据）。
- **WP7 重导入幂等**：portable overwrite 策略下调度按 `(workflow, kind, expr, timezone, misfire)`、钩子按 `(workflow, algo)` **upsert**——命中原位更新（不动运行时状态与凭证摘要），未命中新建；同一 bundle 连续两次导入结果一致（v4 PR_BODY P2-1 披露项实装）；回执 additive `updated`。
- **WP8 工作流模板共享**：`workflows` 加 `template_visibility/template_status/template_published_at/template_source_id`（仅哨兵行消费）；publish/deprecate/market/subscribe 四端点，与图集同口径。

**前端 / 旅程 / 文档**
- WP9：`AtlasMarketPanel` / `AtlasApprovalPanel` / `QaReportDiffView`（挂 AtlasJobExtrasPanel）+ `CostPanel`（挂 MetricsPanel，进度条 role=progressbar）；原生控件键盘可达 + aria-live；i18n zh-CN/en-US 键集一致。
- WP10：旅程 j71（发布到组织 → 另一项目订阅（版本选择）→ 提交评审 → 批准 → 发布 → QA 对比导出）与 j72（成本归集 → 预算阈值事件 → 重导入幂等 API 腿）；registry 末尾追加 2 行。
- WP11：ADR-0338、用户指南 v5 ×2、UBIQUITOUS_LANGUAGE（市场/版本族/审批流/QA对比/运行成本/预算阈值/预算暂停/重导入幂等）、CONTEXT.md。

## 状态机图（审批流）

```
          submit            approve            publish(门禁: QA 1-8 全过)
 draft ─────────→ review ─────────→ approved ─────────→ published(终态)
   ↑                 │  reject(带 reason)
   └─────────────────┘
非法转移（如 draft 直接 publish、published 重复 publish）一律 typed 409；
每步入 atlas_approval_events（actor/from/to/detail 同事务）。
```

## 成本口径说明

- 金额一律 **micro-USD 整数**；`cost_source` 四态闭合沿 ADR-0329（全 provider→provider；全 estimated→estimated；掺 unknown/多源→mixed；空/全 unknown→unknown 且金额 None）。
- run 成本归因三级：`run`（`chat_turn_runtime.run_id` 精确切片）→ `session`（会话级摊派，如实披露非 run 独占）→ `none`（不造数）。`cost_scope` 字段披露归集面。
- 物化 = 终态 run 首次读路径幂等写入（指标/对比/成本端点触发）；执行引擎（workflow_engine.py）零改动。
- 预算基数 = 已物化且精确归属（`cost_scope=run`）的运行成本合计（不含未物化 run、非 run 消耗与 session 摊派块——摊派会把同一会话成本按 run 数重复计入基数，ADR-0338 披露的诚实边界）。

## 兼容性与有意语义变更

- 全部 additive：迁移 0118（新表 ×4 + atlas_templates/workflows 加列；`alembic upgrade head`/downgrade 往返验证，heads 恰 1）；既有响应仅加性键；OpenAPI/字段契约快照已刷新（**BREAKING=0**）。
- **有意语义变更**（v4 PR_BODY P2-1 披露的后续项实装）：portable overwrite 的调度/钩子段从「无条件新建」改为「稳定身份 upsert」；v4 既有用例因身份不同不受影响（回归实测）。
- **P1 守卫段收敛披露（D-1）**：`create_atlas_template`/`delete_atlas_template`/`import_session_endpoint` 三个守卫段在本 PR 以**与 #2411 逐字节相同**的 hunk 收敛（P1 至本波终验仍未合入）。两 PR 携带相同 diff——任一先合，另一方的 rebase/merge 自动去重（相同内容 = 干净合并），零语义分歧。
- **派生水位上抬（D-9）**：`app/core/sqlite_schema.py::_MANAGED_WATERMARK` 0116→0118（该文件头自述的「新修订毕业后上抬」机制；不抬则 fresh SQLite 缺 0117/0118 列——governance 测试实测复现），同步 `tests/unit/test_review_migration_cutover.py` 水位断言（该断言历史上即随水位演进）。
- 所有权邻接文件的最小机械改动（D-2）：`app/schemas/workflow_schedule_schema.py`（响应模型加成本列）、`app/models/project.py`（ORM 列）、`app/main.py` **零改动**（新端点全部挂既有路由文件）、`frontend/lib/api/atlas-jobs.ts`（v5 API 客户端扩展，v4 同款惯例）。

## 测试

- 后端新增 **62** 例：图集 31（市场/版本化 15 / 审批状态机+QA 对比 16，含真实 AsyncSession 路由层 3 例）+ 工作流 31（成本 8 / 预算 8 / 幂等 8 / 共享 7）；新子集连续两遍全绿；全量 `tests/unit/atlas_batch + tests/cartography/atlas_batch + tests/unit/workflow_runtime` 回归 + cutover 见验收清单。
- 迁移实跑三连：fresh upgrade / **legacy 0117 旧行升级回填**（lineage_id=id, version=1, is_latest=1, private, draft）/ downgrade→upgrade 往返且旧行保活；heads 恰 1。
- 前端 vitest 新增 **24** 例（市场 7 / 审批 5 / QA 对比 5 / 成本面板 7）；Playwright j71/j72 通过；29 条 smoke 旅程全过。
- 水位修复后 governance/cutover 17 例回归通过。

## 评审清偿（终验前独立对抗 review，REJECT → 全清偿）

- P0×2：迁移 0118 `server_default` 构造参数 + 显式回填；审批 5 端点双会话（async 归属 + sync 服务）并补真实 AsyncSession 路由层测试。详见 [REVIEW.md](REVIEW.md)（逐项清偿记录 + P3 处置披露）。
- P1×2：批量物化单次 commit + 每 (project, workflow) 一次预算评估 + totals 单列裁剪；审批转移改条件 UPDATE（rowcount→typed 409）。
- P2×5：暂停解除语义六处文档对齐（调高阈值不解除——事件在账即判据）；预算基数只计 `cost_scope=run` 精确归属块；GET approvals 纯投影零写入；旁路失败 rollback；族删 = 整族原子删除（强于评审建议的 409——避免族不可清退死锁，D-13）。

## CHANGELOG 条目（草稿，供 P1 合入时登记）

- PR 本波 p4: 图集 v5（模板版本化 / 跨项目共享市场 / 审批流 draft→review→approved→published / QA 报告对比）+ 工作流 v5（运行成本归集 / 预算阈值事件 / 重导入幂等 upsert / 跨项目模板共享）（ADR-0338，迁移 0118）

## Out of Scope / 边界

- 不做跨组织共享（org 域止于单组织）、订阅侧自动跟踪上游版本、SLA 告警、OAuth 回调型 Webhook。
- 不改 Workflow 执行语义；引擎（workflow_engine.py）零改动；`app/main.py` 零改动。
- 预算基数不含会话聊天用量（ADR-0329 会话面不进本波预算口径）。
- 审批评审面 = 认证用户 + 项目读权限（细粒度 RBAC 不在本波）。
- 不合并 PR、不等线上 CI。
