# LEDGER — P4 工作流运行时 v6

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 1 | 数据层：4 新模型（notifications/governance 三表）+ budget usage_scope 列 + 迁移 0119 + 水位 0119 + cutover 断言同步 | alembic upgrade head（全新 SQLite）通过；heads 恰 1（0119）；重跑幂等；`rg '= 1'` 布尔列零命中 | ✅ | 服务层 notifications → budgets → sla → subscriptions → rbac |
| 2 | 服务层五模块 + 挂点接线（template_sharing/template_market/run_costs/metrics）+ 路由（workflow_schedules SLA CRUD+指标 additive、workflow_templates 订阅+角色、atlas_jobs 订阅+审批 RBAC、workflow_notifications 新文件、main.py +1 include） | `import app.main` 通过；v5 存量预算/共享/成本 30 用例全过 | ✅ | WP8 测试 5 文件 |
| 3 | WP8 测试 5 文件（订阅 14 / 预算 12 / RBAC 12 / SLA 14 / 通知 9 = 61 新用例）；修 3 个真 bug（fire prev_version 顺序、payload code 小写、atlas 门 403 泄露→404） | 5 文件全绿；全目录 658 通过 1 失败（通知跨项目用例台面问题，已修） | ✅ | 后端验证（auth/ruff/快照/两遍） |
| 4 | 后端验证：auth-enforcing 闸通过（新 mutating 端点全带 get_current_user）；ruff --fix 后 All checks passed；OpenAPI 快照刷新（API_SNAPSHOT_UPDATE=1，14 passed）；派生文件全部 fresh（--check 零写入）；`: any` 零命中 | 51 passed（notifications+auth）；46 passed（wiring+fk+sla）；rg exit=1（零命中） | ✅ | WP6 前端（已并行完成：组件+i18n+16 vitest）+ WP7 旅程 + WP9 文档 |
| 5 | WP6 前端（governance.ts 客户端 / SlaPanel / NotificationList / CostPanel 口径切换 / 市场跟踪 UI / i18n zh-en 同键集）+ WP7 旅程 j75/j76 + registry 恰 2 行 + WP9 文档四件 + vitest 16 新用例 + 后端补丁（SLA 窗口过滤诚实化） | vitest 4 文件 30/30 绿；typecheck 0 错；lint --max-warnings 0 过；`: any` 零命中；registry +2 / main.py include +1 / messages.ts·package.json·lock 零改动（requirements.lock 被 refresh 工具环境性重建→已回退） | ✅ | 终验：test:ci ×2 / pytest pass2 / j75-j76 / build / review / PR |
| 6 | 独立对抗 review（第 3 个只读 subagent）：裁定需修 4 P1 + 3 P2 + 9 P3；处置 P1-1/2/3/4、P2-5/7、P3-8/10/12/15 + i18n 棘轮（静态键映射）+ ADR 同步 + 4 个预算测试更新 | 复验全绿：pytest 全目录+auth+市场+迁移 758 passed；test:ci 795 files / 7342 passed / failures=0；j75/j76 Playwright 2 passed；typecheck 0 错；ruff All checks passed；隔离复跑确认 2 例与本波无关的负载 flake | ✅ | build 终验 → rebase → commit → push → PR |
| 7 | 终验收口：build 退出码 0；commit 4893f31bf（66 files，+8613/−125）push；PR #2419 创建（未合并、未等待 CI——协议红线） | PR https://github.com/WindWang2/webgis-ai-agent/pull/2419 | ✅ | 目标完成 |
