# LEDGER — P5 工作流通知投递强化

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| R0 | 开局三读：origin/master 头部=345d3c4aa 确认；PR #2487-2489 开放（P1/P2/P3）、issue 0；worktree 建立；双审计（状态机/载荷产生点/清扫先例/auth 扫描机制）回收；规划 5 文件落盘 | 头部实测一致；迁移单头 0126（文件图解析） | 通过 | WP1 实现 |
| R1 | WP1+WP3 服务层：`_writeback` 条件回写（只在 delivering 落结果）；`sweep_stuck_deliveries`（租约=updated_at 龄 120s，staleness 进 WHERE，reason=lease_expired，同 row id 再投）；`requeue_unattempted_deliveries`（pending∧attempt0∧超 60s，self_heal_count 先扣预算，上限 3）；模型+REASON_LEASE_EXPIRED、+self_heal_count 列；迁移 0127；celery sweep 任务；main.py lifespan 周期（env GIS_WORKFLOW_NOTIFICATION_SWEEP_S=60，shutdown 取消） | `test_v7_notification_delivery_recovery.py` 23/23 绿（含竞态 A/B、末次尝试恰再投一次、双清扫副本、预算先扣、端到端自愈尝试次数=1）；既有 outbound/notifications/subscription_routes 107/107 回归绿 | 通过 | WP2 载荷补齐 |
| R2 | WP2：`budgets._emit_budget_notifications` 批量回查 WorkflowBudget.workflow_id 补齐载荷；`template_subscriptions.fire_version_available` 按 domain 推导 workflow_id + workflow_id_reason 类型化原因；SLA 不动 | `test_v7_notification_payload_workflow_id.py` 14/14 绿（三类键集钉住 + 匹配纠错 + SLA 不变 + 出站透传）；budget/SLA/template 共享面 33/33 回归绿 | 通过 | WP4 后端+前端 |
| R3 | WP4：`delivery_health` 服务（成功率窗口/最近失败原因/滞留 delivering/下次重试；read guard；无 digest）+ `GET /notification-deliveries/health` 路由 + governance wire + `DeliveryHealthPanel.tsx`（原生 SVG 条形 role=img、滞留徽标、按需加载、键盘可达）挂入 SubscriptionPanel + i18n notifications.health.* 14 键（zh/en 同键集纯新增） | 后端 `test_v7_notification_delivery_health.py` 11/11 绿；auth 静态扫描 42/42；路由回归 24/24；前端 vitest 13/13 绿 + SubscriptionPanel 14/14 回归 | 通过 | WP5 签名向量 |
| R4 | WP5：固定向量（secret/ts/body/期望 v1）写入用户指南 + 独立校验示例（纯 stdlib、零仓库 import）+ 指南代码块 exec 用例 | `test_v7_signature_vectors.py` 6/6 绿（向量通过/头构造/篡改与±300s 拒绝/头解析/文档独立示例对同向量通过/零依赖断言） | 通过 | WP6 j93 |
| R5 | WP6：`j93-notification-delivery-health.journey.ts`（订阅握手→预算事件按工作流匹配投递→健康区成功率→失败后重试时间+原因码；有状态内联 stub）；registry.ts 末尾恰 +1 行 | `playwright test --project=journeys`：j93 1/1 绿；既有 j92、j89 原样 2/2 绿 | 通过 | WP7 文档 |
| R6 | WP7：ADR-0359（Status: 已实现）；用户指南（在途卡死自恢复/入队自愈/投递健康节/向量节）；CONTEXT.md 叙事段；词表三面（reason+lease_expired、payload 键集三表钉住、i18n health 14 键 zh/en 一致）；ruff 修复（测试文件 DTZ/F401/F841） | ruff 0 错误；新增四文件 54/54 两遍绿；workflow_runtime 全目录 819/819；auth 扫描 42/42；命名空间键集 zh=194/en=194、70/70 一致；`: any` 0 命中；alembic heads 恰 1（0127）；派生漂移 10 项归属 P2（只记录） | 通过 | 收尾全量 + PR |
| R7 | 独立对抗 review 回收：无 P0 / P1×1 / P2×6。**P1-1 清偿**（幻影租约）：`deliver_one` 认领即 commit（租约可持久）+ 回写后 commit（入队在其后）+ 早退补 result_landed；新增真·两连接可见性钉扎（recovery 14 例）。P2-1/2/4/6 代码修复；P2-3/5 记入 ADR 诚实边界；ADR WP1 条目重写。对照实验：纯净 master 全量 833 文件/7755 tests 全绿（本波 3 次全量各挂 1 个零共享模块文件，均为高负载窗口） | recovery+outbound+routes+payload+health+vectors 152/152 绿；含钉扎用例 24/24；ruff 待复跑 | 通过 | 决定性全量 + 提交 + PR |
| R8 | 决定性全量 `pnpm run test:ci --maxWorkers=2`（安静窗口）：**834 文件 / 7768 tests 全过**（恰比 master 对照多 1 文件 13 tests = DeliveryHealthPanel）；typecheck 0；scoped lint 0（全量 lint 2 问题为 master 既有 P3 面，git show 实证）；截图 p5-health-panel.png 入库；临时截图旅程已删；rebase origin/master 后推送 | `Test Files 834 passed (834)` / `Tests 7768 passed | 1 expected fail`；exit 0 | **完成** | PR #2491 已建（未合并、不等 CI） |

## 结行（收尾盘点）

- PR：https://github.com/WindWang2/webgis-ai-agent/pull/2491（未合并）
- 后端新增 55（≥38）：recovery 24 / payload 14 / health 11 / vectors 6；新增子集两遍绿（97/97 含 auth）
- 前端 vitest 新增 13（≥10）；j93 新增 + j92/j89 原样通过；registry +1 行
- auth 扫描 42/42、PUBLIC_MUTATING_ALLOWLIST 零新增；alembic heads 恰 1（0127，server_default 与模型字面一致，无 Boolean 整数字面量）
- 键集：workflowSchedule zh=en=194、workflowEditor zh=en=70；`: any` 0 命中
- diff 无禁改文件（package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts/messages.ts/CHANGELOG/.goal-loop-ledger/P1-P4 占用面）
- 派生漂移 10 项归属 P2（PR body 记录）；lint 2 个 master 既有问题（P3 面）如实披露
- ADR-0359 Status: 已实现；独立 review 无未处理 P0/P1（P1-1 已清偿并钉扎）
- worktree `../wt-20261220-p5` 保留
- 追记：`pnpm run build` 补跑 1 次（协议收尾口径）——**exit 0**（Compiled successfully 31.9s + 静态页生成完成）；`git diff --check` OK；禁改文件 0 命中复核

| R9 | 集成期更正（2026-12-22，五路合并演练）：P5 迁移与 P4 撞号（双方 0127，`simulate_merge` 判 BLOCKED：序号撞车/同父分叉/allocator 撞号）。本波未按 `docs/dev/migration-protocol.md` 登记段位与领号即写文件，责任在本波。消解：按协议 §6「后写一方重编号」改为 **0128**（挂 `0127_python_workbench_v4` 之后），`.alloc.json` 补登记段位 + 预留；ADR-0359/CONTEXT.md 同步更正 | `alloc_migration.py --check` 与 `alembic heads` 见集成分支验证 | 通过 | — |
| R10 | 五路集成验证（2026-12-22，集成分支 `zcode/merge-p1-p5-integration-20261222`）：P1–P5 顺序并入；追加型冲突两侧保留（MASTER_CI_STATUS / UBIQUITOUS_LANGUAGE / registry.ts 按 j93→j94→j95）；派生文件在完整树再生成（OpenAPI 916→921，+5 端点 0 删除）；P4 四端点补登 owner-isolation 矩阵（P3 已补 publish，P4 漏标——集成期发现的门禁回归）；P5 词表补 ADR-0359 五术语 | CI 失败用例并集：master 18 红 → 集成树 11 红、新增失败 0；宽面后端 1873 过；typecheck/lint/vitest(836 文件 7803 例)/build 全过；冒烟 52 过（j95 负载敏感：串行 5/5、并发 2/3）；alembic 单头 0128、alloc --check、集成预检 exit 0、ruff 通过；派生漂移仅 lockfile-freshness（上游新发 fastapi 0.168.4，保留已验证的 0.168.3） | 通过 | 合并 |
