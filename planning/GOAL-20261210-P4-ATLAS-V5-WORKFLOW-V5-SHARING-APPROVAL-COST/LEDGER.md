# LEDGER — GOAL-20261210-P4(本波专用,不改共享总账)

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| R0 | worktree(基线实测前移→6c8d87af5)+venv+pnpm+开局三读+2 只读审计 subagent | alembic heads=1(0117);auth 测试基线 1F41P(P1 所辖);collect 216/567 | 通过 | R1 迁移 |
| R1 | 迁移 `0118_atlas_v5_workflow_v5`(atlas_templates 8 列+2 索引;atlas_approvals/atlas_approval_events/workflow_budgets/workflow_budget_events 4 新表;workflows 4 列)+ 模型(atlas_template.py 扩列、atlas_approval.py、workflow_budget.py、project.py 扩列+再导出、models/__init__.py 注册) | `alembic upgrade head` 成功、heads 恰 1、downgrade→upgrade 往返成功、ORM create_all 列集==迁移列集 | 通过 | WP1+WP2 |
| R2 | WP1+WP2 服务(template_market.py)+7 端点+apply 版本选择+15 例 REST 测试 | 15 passed | 通过 | WP3 |
| R3 | WP3 服务(approvals.py)+5 审批端点+WP4 服务(qa_report_diff.py)+qa-report-diff 端点+13 例 | 13 passed | 通过 | WP5 |
| R4 | WP5 服务(run_costs.py)+metrics 成本列+compare 成本差异+costs 端点+7 例 | 7 passed | 通过 | WP6 |
| R5 | WP6 服务(budgets.py)+5 预算/事件端点+tick 预算暂停(budget_paused 落账)+7 例 | 7 passed | 通过 | WP7 |
| R6 | WP7 portable overwrite 幂等 upsert(调度身份元组/钩子 algo 认领式)+8 例 | 8 passed(+v4 portable 11 例不回归) | 通过 | WP8 |
| R7 | WP8 服务(template_sharing.py)+4 端点+7 例 | 7 passed | 通过 | 回归+前端 |
| R7b | 回归子集(schedules/metrics/portable/templates/compare/atlas_templates) | 68 passed | 通过 | 全量回归(后台) |
| R8 | WP8 服务+4 端点+7 例;WP3 补 2 例(unknown_action/jobs_isolated) | 20 passed | 通过 | 回归 |
| R9 | 挂载:extras 面板 3 组件 + MetricsPanel 挂 CostPanel;i18n zh/en atlasGrid(market/approvals/qaDiff)+workflowSchedule(costs) | tsc×2 配置 0 退出 | 通过 | 组件测试 |
| R10 | vitest 24 例(市场 7/审批 5/QA diff 5/成本 7);修 3 处断言(describeApiError 透传/None 门配对/org 域判定) | 24 passed | 通过 | 旅程 |
| R11 | j71/j72 + registry 末尾 2 行;修 j72 的 conflict_policy payload | 29 smoke 全过(j71/j72 + 既有 27) | 通过 | 契约 |
| R12 | 契约:scope 矩阵(27 新行)/字段契约/OpenAPI 快照/api-docs/execution-catalog/quality-manifest/release-readiness 再生成 | refresh_derived_artifacts --check 全 fresh;PNG 噪声还原(D-10) | 通过 | 回归 |
| R13 | 水位上抬 0116→0118(sqlite_schema.py 文件头自述机制)+ cutover 断言同步;governance 两例根因修复 | 17 passed;全量回归 838 过 2 败→修复 | 通过 | 终验 |
| R14 | ruff 全仓清 3 错;auth 测试:P1 守卫段以 #2411 逐字节 hunk 收敛(D-1) | ruff 全绿;auth 42 passed | 通过 | 终验×2 |
| R15 | 独立对抗 review:**REJECT**(P0×2/P1×2/P2×5/P3×6)→ REVIEW.md 留档;逐项清偿开工 | 结论入档 | 记录 | R16 清偿 |
| R16 | P0-2 迁移重写(server_default 构造参数+两表显式回填+downgrade 索引序);P1-2 转移条件 UPDATE(rowcount→409);legacy 0117 行实测回填 | 迁移实跑:heads=1/fresh/legacy 回填/往返保活 全绿;approvals 13 passed | 通过 | R17 |
| R17 | P0-1 审批 5 端点双会话改写(Edit 逐段,async 归属+sync 服务)+P2-3 GET 纯投影零写入;补真 AsyncSession 路由层 3 例+修测试 wart | ruff 绿;approvals 16 passed | 通过 | R18 |
| R18 | P1-1 物化批量单 commit+每作用域一次评估+totals 单列裁剪;P2-2 基数只计 cost_scope=run;P2-4 旁路 rollback;P2-5 族删=整族原子删除;P2-1 暂停解除六处文档对齐;钉扎测试 ×3(run_costs/budgets/market);P3 两项披露不取(D-15) | ruff 绿;run_costs 8+budgets 8+market 15 passed | 通过 | R19 复验 |
| R19 | 复验轮:后端全量回归(tpl_env 补 get_current_user 覆盖——D-1 收敛连带,10 败→855 全过);迁移实跑三连;auth 42;新子集×2(62+62);ownership 水位 116→118(preflight migration_heads 红→绿,117 为 v4 漏推);OpenAPI 显式闸+refresh 链 | 855 passed/0 failed;heads=1;legacy 回填断言;62×2;preflight [ok];refresh --check 全 fresh;contract drift 0/0/0 | 通过 | 终验前端 |
| R20 | 终验前端:lint/typecheck 0 退出;test:ci 满套件 792 files/7320 passed 0 failed(有一次 import-workbench 偶发 1 败→单文件 13/13 复跑绿,前后满套件均绿);build 两次网络 TLS 失败→NEXT_FONT_GOOGLE_MOCKED_RESPONSES 离线 mock(指向 .next/dev 真实 woff2 缓存)exit 0→纯净网络 build 也 exit 0 | 全 0 退出 | 通过 | 提交+PR |
