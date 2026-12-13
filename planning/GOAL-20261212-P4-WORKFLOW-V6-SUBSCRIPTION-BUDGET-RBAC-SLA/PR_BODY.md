# p4: 工作流运行时 v6 —— 模板订阅自动跟踪 + 统一预算口径 + 审批 RBAC + 运行 SLA 监控与通知事件（ADR-0341）

> GOAL-20261212-P4-WORKFLOW-V6-SUBSCRIPTION-BUDGET-RBAC-SLA ｜ 基线 origin/master `55aff956c` ｜ 分支 `zcode/p4-workflow-v6-subscription-budget-rbac-sla-20261212-55aff956`

## 摘要（九工作包全交付）

ADR-0338 的四项 Out-of-Scope 明示后续全部补齐（详见 [ADR-0341](docs/adr/0341-workflow-v6-subscription-tracking-unified-budget-rbac-sla-notifications.md)）：

1. **WP1 订阅自动跟踪**（迁移 0119 `template_subscriptions`）：订阅登记行（`tracking ∈ latest/pinned` 默认 pinned、`auto_upgrade` opt-in、`last_seen_version` 幂等基线）；上游发布（图集 create_version/publish、工作流行 version 推进后再发布）→ `tracking=latest` 订阅方 typed `template_version_available` 通知（同版本幂等）；升级草稿 = 工作流哨兵行原位更新 / 图集副本族新版本行；兼容性判定 `parameter_schema_compatibility`（field_removed/type_changed/enum_narrowed/required_added + 旧 param_values 复验）→ 不兼容 typed 422 `template_upgrade_incompatible`（字段级原因；自动升级拒绝但事件仍发出）。
2. **WP2 统一预算口径**：`workflow_budgets.usage_scope ∈ workflow_runs（默认=v5 基数）/chat_sessions/all`（chat 口径仅项目级承载）；chat 聚合 = `session_source_policies` 桥 → `chat_turn_runtime`+`chat_usage_records` **只读消费**（chat 实现零改动）；chat/all 口径读路径重评估（合成触发键 `chat:YYYY-MM-DD` 每日幂等）；事件 additive `usage_scope`+`usage_breakdown_json` 来源拆分；事件联动通知。**词差披露**：任务书 "scope" 落为列名 `usage_scope`（v5 `scope`=目标维度，冲突不可复用）。
3. **WP3 审批 RBAC**：新表 `approval_role_grants`（project×user 多角色 submitter/reviewer/publisher）；**owner/项目写权限恒超集（v5 零回归，存量用例钉扎）**；有授权行的只读成员按角色判定，缺角色 typed 403 `approval_role_required`；无授权 404 不泄露；图集审批四端点加宽（非属主授权成员可达）；模板 publish/deprecate 角色闸（workflow + atlas 两侧）。
4. **WP4 运行 SLA**：`workflow_slas`（三判据可空、至少一项）；**读路径物化评估**（不改执行引擎；`last_evaluated_run_id` 每 run 幂等）；排队判据仅调度 run 有证据面（手工 run `queue_evidence=none` 跳过不造数）；状态机 `sla_breached`/`sla_recovered`（首评违约也发）；指标端点 additive 达成率（`sla_compliance_rate/evaluated_runs/count/breach_reasons`）+ 独立端点。
5. **WP5 通知总线**：`workflow_notifications`（4 态 CHECK 词表、project 反规范化、payload 引用式、read_at 幂等已读位）；三写入面全走 SAVEPOINT 旁路（失败只回滚通知行）；`GET /projects/{p}/workflow-notifications`（分页/类型/未读过滤）+ `POST …/{id}/read`；`app/main.py` 恰 +1 行 include。
6. **WP6 前端**（零新依赖）：CostPanel 口径切换（chat/all → 项目级承载）、`SlaPanel`（原生 SVG 达成率环 role=img）、`NotificationList`（类型过滤+已读）挂 MetricsPanel、市场面板跟踪/固定开关+新版本徽标+升级按钮；i18n zh-CN/en-US 同键集（只增键，`messages.ts` 零改动）。
7. **WP7 旅程**：j75（跟踪开关→上游发新版→徽标→兼容升级→不兼容 typed 拒绝 API 腿）、j76（建 SLA→达成率环→breached 通知→已读→recovered 在账→口径切换 payload API 腿）；registry 末尾恰 +2 行。
8. **WP8 测试**：后端新增 **61** 例（订阅 14/预算 12/RBAC 12/SLA 14/通知 9），`tests/unit/workflow_runtime` 累计 **659**（≫160）；前端 vitest 新增 **16** 例。
9. **WP9 文档**：ADR-0341（Status: 已实现）+ 用户指南 `workflow-runtime-v6.md` + 词表 6 词条 + CONTEXT.md 条目。

## 角色矩阵（WP3）

| 动作 | owner / 项目写权限 | 授权成员（角色匹配） | 授权成员（缺角色） | 无授权非属主 |
|---|---|---|---|---|
| submit | ✅ 超集 | ✅ submitter | **403 approval_role_required** | 404 |
| approve / reject | ✅ 超集 | ✅ reviewer | **403** | 404 |
| publish（图集 job） | ✅ 超集 | ✅ publisher | **403** | 404 |
| publish / deprecate（模板） | ✅ 超集（v5 归属面不变） | ✅ publisher | **403** | 404 |

## SLA 口径说明

- 运行时长 = `started_at → completed_at`（终态）；成功率 = SLA 窗口（默认 30 天）终态 run 成功率；排队 = `workflow_schedule_runs.triggered_at → run.started_at`（仅调度 run 有证据面，手工 run 跳过并披露）。
- 评估挂**终态 run 首次读路径**（指标/成本/SLA 面板），`last_evaluated_run_id` 每 run 幂等——执行引擎零改动（`workflow_engine.py` 非本波所有权）。
- 状态机：首评违约发 `sla_breached`；`breached→ok` 发 `sla_recovered`；首评达标不发。

## 验收命令与结果（实测）

| 命令 | 结果 |
|---|---|
| `pytest tests/unit/workflow_runtime --no-cov -q`（修复前基线两遍） | 659 passed ×2 |
| `pytest tests/unit/workflow_runtime tests/test_api_auth_required.py tests/unit/atlas_batch/test_atlas_template_market.py tests/test_deploy_migration_wiring.py tests/test_sqlite_fk_noop_contract.py tests/unit/test_review_migration_cutover.py --no-cov -q`（review 修复后终验） | **758 passed, 0 failed** |
| 新增用例分布 | 订阅 14 / 预算 12 / RBAC 12 / SLA 14 / 通知 9 = **61**（分项 ≥10/8/8/8/6 全达标；非法角色动作与不兼容升级均 typed 拒绝面各有专项用例） |
| `alembic upgrade head`（全新 SQLite）+ `alembic heads` | 通过；恰 1 头 `0119_workflow_v6_governance`；重跑幂等；`rg '= 1'` 布尔列零命中 |
| `pytest tests/test_api_auth_required.py -q` | 通过（42 passed）；PUBLIC_MUTATING_ALLOWLIST 零新增 |
| `pnpm run test:ci --maxWorkers=2` | **795 files / 7342 passed / failures=0**（修复后终验；此前两遍：7340+2 i18n 棘轮红→修复→7343/0 绿；另 2 例 grid-editor 焦点与 data-plane perf 为与本波无关的负载 flake，隔离复跑 16/16 过） |
| Playwright j75 / j76（mock 档，`--workers=1`） | **2 passed** |
| `pnpm run lint` / `pnpm run typecheck` | 退出码 0 / 0 |
| `rg -n ": any" frontend/components/workflow frontend/lib/workflow` | 0 命中 |
| `ruff check app/ tests/ main.py manage.py` | All checks passed |
| OpenAPI 快照（显式闸）+ `refresh_derived_artifacts.py` | API_SNAPSHOT_UPDATE=1 通过；派生文件全部 fresh；**唯一漂移项 = `lockfile-freshness`**（`requirements.lock` 为 P1 所有权且 refresh 工具按当前 PyPI 索引重编译出 fastapi 0.168.0——本波零触碰并回退该环境性重建；随 P1 #2416 合并收敛） |
| `git diff --check` | 零空白错误 |
| `git diff --name-only origin/master` | 不含 `frontend/package.json`、`pnpm-lock.yaml`、`frontend/lib/i18n/messages.ts`、`quality-e2e.yml` 及 P1/P2/P3/P5 占用文件 |
| `pnpm run build` | 终验一次通过（见下方回填） |

## CHANGELOG 条目草稿

```
### Added（0.1.13 候选）
- 工作流运行时 v6（ADR-0341）：模板订阅自动跟踪上游版本（tracking/auto_upgrade/typed template_version_available + template_upgrade_incompatible）、统一预算口径 usage_scope（运行+会话聊天，chat 只读消费）、审批细粒度 RBAC（approval_role_grants + typed 403 approval_role_required）、运行 SLA 监控（读路径评估 + sla_breached/sla_recovered + 达成率）、项目级通知事件总线（workflow_notifications 4 态 + 已读标记）。
```

## 边界与披露

- 不做跨组织共享 / OAuth 回调型 Webhook / 外部告警渠道；不改 Workflow 执行语义；`workflow_engine.py` 零接触。
- `template_market.py` 实际是 v5 订阅/发布宿主（任务书所写 `atlas_templates.py` 为 CRUD 基座）——按「仅订阅跟踪」口径作用于实际宿主（各挂点 ≤2 行）。
- `atlas_jobs.py` 除订阅新端点外含 WP3 审批角色闸（WP3 任务面的宿主文件；`_approval_target` 非属主分支 + 四端点 `ensure_approval_role`）。
- `requirements.lock` 曾被 `refresh_derived_artifacts.py` 的 lockfile 步骤环境性重建（fastapi 0.168.0 漂移）→ **已回退**（P1 所有权红线）。
- 平行波：P1 #2416 / P2 #2417 / P3 #2418 尚 OPEN；本分支 rebase 时保留双方（`app/main.py` 双 include 行、registry 双 2 行、CONTEXT/词表双词条——DEDUP_MATRIX 有记录）。

🤖 Generated with ZCode
