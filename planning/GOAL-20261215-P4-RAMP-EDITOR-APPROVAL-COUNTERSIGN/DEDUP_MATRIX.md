# DEDUP_MATRIX — GOAL-20261215-P4

| 占用方 | 占用面 | 本波触碰策略 |
|---|---|---|
| P1（#2456 open） | 依赖文件、前端全局检查、派生文件基线、CHANGELOG.md | 本波不改 CHANGELOG / package.json / pnpm-lock / eslint.config.mjs / playwright.config.ts；派生刷新若漂移属 P1 基线 → stash 复跑实证后不越界 |
| P2 | 六分片残余测试 | 无交集 |
| P3 | `python_exec` 接口、`frontend/components/python-workbench/**`、迁移号 **0121**、app/main.py +1 行（include_router python_exec） | 本波迁移领 **0122**；app/main.py 仅本波 1 行 include_router(ramp_editor)；rebase 后双方 include_router 并存；0121 若已上 master → 本波 down_revision 改链 0121（DECISIONS D7） |
| P5 | Pi 文件 | 无交集 |
| 12-12 P4（已合） | 审批细粒度 RBAC（approval_rbac.py） | 只**复用**（ensure_approval_role / granted_roles），不改其语义 |
| 12-12 P4 候选 | 「自定义色带编辑器」未入选 | 本波即其入选实现，无重复在制 |
| 共享基建 | `app/models/__init__.py`（模型注册 import）、`app/core/sqlite_schema.py`（水位常量）、`tests/unit/test_review_migration_cutover.py`（水位断言 2 处）、`app/main.py`（1 行） | 最小行数触碰，rebase 冲突面小；逐项在此登记 |
| `workflow_templates.py` | ADR-0341 approval-roles 路由已在其内 | 本波仅审批段增量：publish gate 接线（≤5 行）+ 会签端点段 |
