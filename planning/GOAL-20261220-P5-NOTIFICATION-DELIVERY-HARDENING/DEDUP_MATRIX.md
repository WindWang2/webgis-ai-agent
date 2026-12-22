# DEDUP MATRIX — 与并行波次（P1 #2487 / P2 #2488 / P3 #2489）的占用面隔离

| 面 | 本波触碰 | 并行占用方 | 隔离判定 |
|---|---|---|---|
| `app/services/workflow_runtime/{budgets,sla,template_sharing,template_subscriptions,notifications,notification_delivery}.py` | 事件记录处载荷补齐 + 投递状态机 | P1 声称占「工作流文件」——但其 PR 主题是流水线依赖链提速（CI/lint/制图闸门），不触这些文件的运行时语义 | 监控 rebase 冲突 |
| `app/api/routes/notification_subscriptions.py` | +health 端点 | 无（P1-P3 PR 均不触） | 安全 |
| `app/main.py` | lifespan 周期清扫（+~30 行） | 无开放 PR 触及 | 镜像 recovery 先例 |
| `app/models/workflow_notification_outbound.py` | reason 词表 +1 常量 | 无 | 安全 |
| `migrations/versions/0127_*.py` → `0128_*.py` | 新列 self_heal_count | P4 的 0127（ADR-0358）——集成期撞号 | 初版未领号取 0127；集成期按协议重编 0128（见 LEDGER R9） |
| `frontend/components/workflow/notifications/**`、`lib/workflow/governance.ts` | 健康区组件 + wire | P3 占「地图与故事组件」（map/story 面） | 不相交 |
| `frontend/messages/{zh-CN,en-US}/workflowSchedule.json` | 仅新增键 | 无 | 安全 |
| `frontend/e2e/journeys/j93-*.ts`、registry.ts 末尾 +1 | 新增 | P3 占 j94 | 编号错开 |
| 禁改确认 | 不动 package.json/pnpm-lock/eslint.config.mjs/playwright.config.ts/messages.ts；不动 P2 派生文件/CHANGELOG/.goal-loop-ledger；不动 P3 ssrf_http/strict 清单；不动 P4 python_exec/j95 | — | 派生文件漂移（refresh --check）只在 PR body 记录归属 P2 |

注：template_subscriptions.py 在目标标题的并行波次清单里未列（列的是 template_sharing.py），但目标正文 WP2 说「模板新版本事件」且已知产生点在 template_subscriptions.py（template_sharing.py 只是调用方）——属「与通知事件相关的路径」，本波所有者。
