# p5: 工作流通知投递强化——在途发送恢复 + 按工作流维度的可靠匹配 + 入队失败自愈 + 投递健康视图 + 签名向量（ADR-0359）

## 摘要

把 ADR-0356 通知出站如实披露的三个残余修掉，并补投递可观测性：

1. **WP1 在途发送恢复**：`delivering` 行以 `updated_at` 龄为隐式租约
   （120s，与手动重投超龄判定同源）；清扫器把过期行判「结果未知」
   （`lease_expired`，不改写既有结果字段）并以**同一投递标识**再投
   （接收方去重安全）；`deliver_one` 回写改条件 UPDATE——清扫与回写
   双向交错零覆盖（竞态用例钉扎）；末次尝试崩溃的行恰再投一次
   （MAX_ATTEMPTS 语义保持，测试钉 attempts=6）。
2. **WP2 按工作流匹配纠错**：预算阈值事件批量回查预算行补
   `workflow_id`；模板新版本事件按域推导 `workflow_id` + 类型化
   `workflow_id_reason`（workflow 域模板行即 Workflow 行；atlas 域
   None + `template_not_workflow_bound`）；SLA 不动；`_matches` 一字
   未改——按工作流订阅对预算事件由「无键不匹配」纠错为「按其工作流
   匹配」（无过滤订阅行为不变）。
3. **WP3 入队失败自愈**：迁移 0127 `self_heal_count` 预算列；超 60s
   无尝试记录的 pending 行先扣预算再补队（每行上限 3，入队再失败也
   计入）；端到端用例证明零人工完成投递（尝试次数恰 1）。
4. **WP4 投递健康**：`delivery_health` 聚合（窗口成功率——无投递
   None 不虚构 100%、最近失败原因码、滞留 delivering 数、下次重试）
   + `GET /notification-deliveries/health`（auth-enforcing）+
   `DeliveryHealthPanel`（原生 SVG 条形 role=img、滞留徽标、按需
   加载、键盘可达；zh/en 14 键纯新增）。
5. **WP5 签名向量**：指南固定向量表 + **独立 stdlib 校验示例**（零
   仓库 import）；测试提取指南代码块 exec 对同一向量验证（文档即用例）。
6. **清扫接线**：celery 任务 `workflow_notification_delivery_sweep`
   + main.py lifespan 周期（`GIS_WORKFLOW_NOTIFICATION_SWEEP_S`，默认
   60s，≤0 关闭；镜像 stale-job/recovery 先例；多副本条件更新安全）。

## 事件载荷键集表（测试钉住）

| 事件 | 键集（精确） | 变化 |
|---|---|---|
| `sla_breached` / `sla_recovered` | `sla_id, scope, workflow_id, run_id, violations, prev_state, success_rate`（8 键） | 无（钉住） |
| `budget_threshold_exceeded` | `budget_id, run_id, workflow_id, cost_micro_usd, threshold_micro_usd, cost_source, scope, usage_scope, usage_breakdown`（9 键） | **+`workflow_id`**（预算行所属工作流；project 口径 None） |
| `template_version_available` | `subscription_id, domain, workflow_id, workflow_id_reason, source_template_id, source_lineage_id, new_version, prev_version, subscriber_template_id, auto_upgrade`（10 键） | **+`workflow_id` +`workflow_id_reason`**（`template_workflow_bound` / `template_not_workflow_bound`） |

## 签名固定向量（指南「固定测试向量」节）

| 项 | 值 |
|---|---|
| SECRET | `whsec_vec20261220_deadbeefcafe0123456789` |
| t | `1797724800`（2026-12-20T00:00:00Z） |
| v1 | `32a090d5832711961c263a8b9b656dc63f48974a13958d7d8db90cf861a4c2de` |
| 头 | `t=1797724800,v1=32a090d5…c2de` |

独立示例：`docs/user-guide/workflow-notification-outbound.md`（纯
`hashlib`/`hmac`，`test_v7_signature_vectors.py` 提取并 exec 验证）。

## 测试分布

- 后端新增 **55** 例（要求 ≥38）：
  - `test_v7_notification_delivery_recovery.py` 24（WP1 在途恢复/竞态 14——含
    「发送途中另一连接可见持久租约」真·两连接钉扎 + WP3 自愈 10，
    含端到端「入队失败零人工投递成功、尝试次数=1」）
  - `test_v7_notification_payload_workflow_id.py` 14（三类键集钉住 + 匹配纠错 + SLA 不变）
  - `test_v7_notification_delivery_health.py` 11（聚合 7 + 路由 4）
  - `test_v7_signature_vectors.py` 6
- 前端 vitest 新增 **13** 例（DeliveryHealthPanel；要求 ≥10）
- 回归：workflow_runtime 全目录 819/819；auth 扫描 42/42；既有
  SubscriptionPanel vitest 14/14；预算/SLA/模板共享面 33/33

## 独立 review（无未处理 P0/P1）

无 P0；P1×1 已清偿（**幻影租约**：初版认领不提交使 `delivering` 在
生产中永不可持久——清偿为「认领即提交」，ADR WP1 条目 2 重写，真·
两连接可见性用例钉扎）；P2×6：5 条代码处置（注释失实/任务体 fail-open/
早退 result_landed/迁移 server_default 字面统一）、2 条记入 ADR 诚实
边界（broker 长断连下自愈预算烧尽、竞态用例为顺序模拟+两连接补强）。
全文见 `planning/…/REVIEW.md`。

## 截图

- 投递健康区（j93 旅程路径）：`planning/GOAL-20261220-P5-NOTIFICATION-DELIVERY-HARDENING/` 下随旅程跑补充；面板入口 = 工作流详情 → 指标 tab → 通知面板「投递健康」区（`wf-health-panel`）。

## CHANGELOG 条目（草稿，不改 `CHANGELOG.md`——P2 占用面）

```text
### Added
- 工作流通知投递强化（ADR-0359）：在途投递租约清扫（lease_expired
  同标识再投）、入队失败自愈（self_heal_count 有界补队）、投递健康
  只读视图（成功率/失败原因码/滞留/下次重试）与通知面板「投递健康」
  区；签名固定向量与接收方独立校验示例。

### Fixed
- 预算阈值与模板新版本事件载荷补齐 workflow_id（模板带类型化
  workflow_id_reason）——按工作流过滤的订阅首次对这两类事件真正生效
  （行为纠错，SLA 事件行为不变）。
```

## 派生文件漂移（归属 P2，按协议只记录不刷新）

`refresh_derived_artifacts.py --check` 10 项漂移：api-docs /
RELEASE_READINESS / endpoint-scope-matrix / field-contract-snapshot /
generated-artifacts / lockfile-freshness / openapi-snapshot 等——其中
openapi/scope-matrix/api-docs 漂移含本波 1 个新端点（GET
/notification-deliveries/health）的机械增量；派生文件为 P2 占用面，
P2 合并时统一刷新闭合。

## 已知边界（诚实披露）

- 全量 `pnpm run lint` 有 2 个 **master 既有**问题（`git show
  origin/master` 实证，`7778d4196` 引入，位于 P3 占用的
  `components/map/`：profile-cursor-overlay.test.tsx 的 `require()`
  import、legend-authored-items.test.tsx 的未用 `screen`）——本波
  禁改该面；本波全部触碰文件 scoped eslint `--max-warnings 0` 退出码 0。
- 对照实验：纯净 master（345d3c4aa）全量 `test:ci` 同机同命令 **833
  文件 / 7755 tests 全绿**；本波在负载更高窗口的三次全量各挂 1 个
  零共享模块、与 master 字节相同的 UI 交互测试（隔离运行两环境全过）
  ——机器安静窗口的决定性全量结果见验收清单。

## Out of Scope

跨组织订阅；短信/IM 适配；邮件渠道（登记未实现不变）；出站策略修改
（egress/SSRF 只读消费；签名/握手/目标校验不放宽）；预算/SLA/模板
共享语义（只改事件记录处载荷）；重试链（retrying）行的自动自愈。
