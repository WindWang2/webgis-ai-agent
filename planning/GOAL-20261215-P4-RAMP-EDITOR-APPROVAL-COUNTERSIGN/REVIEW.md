# REVIEW — 独立对抗 review（2026-12-16，第 3 个只读 subagent）

## 结论：ACCEPT-AFTER-FIXES（当轮清偿完毕）

| 级别 | 位置 | 问题 | 清偿 |
|---|---|---|---|
| P1-1 | `approvals.py::submit_for_review` | 非法 submit（review 态重复提交 typed 409）在转移**前**已重建会签配置 → 脏状态泄漏（改写门槛/清零在途批准/阻断发布） | ✅ 转移先行：`transition` 成功后才 `ensure_config(recreate)` + 投影列；非法转移零副作用。回归测试 `test_illegal_submit_leaves_no_countersign_dirty_state` |
| P1-2 | `approvals_countersign.py` | 两位评审者委派同一被委派方 → `_active_incoming_delegation` scalar_one_or_none 抛 MultipleResultsFound → approve 500 | ✅ 委派面新增「被委派方至多一条活跃委派」typed 409 `approval_delegation_active_exists`；查询面改 `.first()` 兜底。回归测试 `test_delegatee_holds_at_most_one_active_delegation` |
| P2-1 | `atlas_jobs_v5.py::_approval_error_status` | `atlas_approval_not_found` 404→422 映射回归（重构时丢失原映射） | ✅ 补回 404 集；路由级回归断言（无审批行 approve → 404 + typed code） |
| P2-2 | `workflow_templates.py` countersign-config | 硬编码 `recreate=True` → 重复调用静默清零既有批准 | ✅ `recreate` 降为请求体显式旗标（缺省 False 幂等返回既有 active 配置） |
| P2-3 | `check_integration_preflight` | ownership.json `migration_watermark=120` 未随 0122 推进； readiness 生成物被绕主管线手改 | ✅ watermark 120→122（0121=P3、0122=本波）；生成物从 HEAD 恢复后走规范 `refresh_derived_artifacts.py` 管线再生 |
| P3 | `test_countersign_routes_full_cycle` | 高负载下双引擎单 SQLite 文件偶发竞争（4 跑 1 失败，带 coverage 复跑通过；非确定性缺陷） | 记录在案，不阻塞合入；CI 复现时保留现场再查 |

## 边界复核（reviewer 确认）

- PUBLIC_MUTATING_ALLOWLIST 零新增；全部 mutating 端点强制 `get_current_user`
- 单审批语义零变化（无 active 配置 = ADR-0338 原行为逐项一致）
- 不触碰 frontend/package.json、pnpm-lock.yaml、eslint.config.mjs、playwright.config.ts、mapspec_schema.py 字段定义
- `app/main.py` 仅本波 1 行 include_router；迁移号 0122（避开 P3 的 0121）
