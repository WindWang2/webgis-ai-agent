# BASELINE — P4 工作流运行时 v6（订阅跟踪 / 统一预算 / 审批 RBAC / SLA / 通知）

- 日期：2026-12-13（任务书 2026-12-12）
- 基线：origin/master `55aff956c`（Merge PR #2415，P3 已并入；P1 #2411、P2 #2414 亦已并入 master，但 P1/P2/P3 的 PR #2416/#2417/#2418 尚 OPEN——三者分支均基于同一基线，本波 rebase 时保留双方改动）
- worktree：`../wt-20261212-p4`，分支 `zcode/p4-workflow-v6-subscription-budget-rbac-sla-20261212-55aff956`
- 前端依赖：`pnpm install --frozen-lockfile` 退出码 0（零新增依赖，锁文件不动）
- 后端环境：复用主仓 `.venv`（Python 3.12.15，pytest 9.2.0 / fastapi 0.167.0 / sqlalchemy 2.0.59 / alembic 1.20.1）
- ADR 编号：0341（当前 master 最大 0339，P3 占 0340——#2418 已含 `docs/adr/0340-yearbook-local-cartography-workbench.md`）

## 基线实测

- `tests/unit/workflow_runtime` 现有 **598** 个用例（本波新增 ≥45 后累计远超 ≥160 Oracle；分项下限：订阅 ≥10 / 预算 ≥8 / RBAC ≥8 / SLA ≥8 / 通知 ≥6）
- v5（ADR-0338）已落地：模板版本化（lineage_id/version/is_latest）、跨项目共享（订阅 = 复制为订阅项目私有哨兵行，溯源 `template_source_id`）、审批状态机（draft→review→approved→published）、`workflow_budgets` + `workflow_budget_events`（基数 = cost_scope=run 已物化成本）、重导入幂等
- 迁移头：0118（`0118_atlas_v5_workflow_v5`，revises 0117）；Boolean 教训：0118:83 `SET is_latest = 1` 整数字面量是 P1 修复对象，本波新迁移一律布尔字面量 `sa.true()/sa.false()`
- auth 闸：`tests/test_api_auth_required.py` AST 全标识符匹配，新 mutating 端点从第一版带 `get_current_user`；`PUBLIC_MUTATING_ALLOWLIST` 零新增
- 派生文件闸：新增端点后需 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` 刷 OpenAPI 快照 + `python scripts/refresh_derived_artifacts.py` 再生成（api-docs.md / endpoint-scope-matrix.csv / quality 链），`--check` 退出码 0 收口

## 平行波占用面（越界即不合格）

- P1（#2416 OPEN）：迁移 0118、Ruff、lock、`CHANGELOG.md`、派生文件基线、`.goal-loop-ledger.md`
- P2（#2417 OPEN）：六分片残余测试 harness（`tests/unit/gis_tool_conformance/test_live_registry_audit.py` 等 3 文件）
- P3（#2418 OPEN）：年鉴/本地制图（`local_yearbook.py`、`frontend/components/yearbook/**`）、`app/main.py` +1 行 include（`local_yearbook` router）、`frontend/e2e/helpers/registry.ts` 末尾 j73/j74 两行、`frontend/lib/i18n/messages.ts`、`CONTEXT.md`、`UBIQUITOUS_LANGUAGE.md`（双方各增词条，rebase 保留双方）
- P5：Pi 文件与 `app/services/chat/**` 实现（本波只读消费用量汇总）
