# BASELINE — GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK

- 基线：origin/master `029fc4c79`（2026-12-13，#2437 合并后）。worktree：`../wt-20261213-p1`，分支 `zcode/p1-gates-alloc-governance-debt-lock-20261213-029fc4c7`。
- CI 证据：run 49074182547（CI/CD Pipeline @ d018321bb，#2437 只改 docs）。
  - DB Migration Gate（job 150992635511）：`alloc_migration.py --check` 两条「前缀 0119 未在任何段位/legacy 登记」。
  - 分片 4（job 150992635605）：CI workflow 治理三例红（derived-artifacts-refresh permissions/cancel-in-progress）。
  - Code Quality（job 150992635462）：Debt Ratchet——routing.py except_silent 2>1（L95/L498）、atlas_jobs.py god_modules 2161 行、dict_str_any 9629>9530。
  - Dependency CVE Audit（job 150992635466）：Lockfile Freshness 差异（filelock 4.5.1→4.5.3、soupsieve 4.1.4→4.1.5）。
  - 分片 2（job 150992635406）：test_adr_numbering 术语表矩阵缺 0340/0341 两节。
  - 分片 5（job 150992635593）：migrations/env.py 缺 5 个模型模块 import。
  - 分片 3（job 150992635490）：tests/integration/test_skill_api.py 匿名/合成 token 期望 200 实得 401；分片 4：test_geocompute_v6_routes.py:260 admin 期望 200 实得 403。
- 领先事实：`alembic heads` 基线恰 1 头（0119_yearbook → 0119_workflow_v6_governance → 0118）；`.alloc.json` 最大段位 `zcode/p4-atlas-v5-workflow-v5: 0118`；ADR 0340–0342 已占用；CHANGELOG 最新 0.1.12。
- 并行波次占用：P2（python 工具/portable_session）、P3（年鉴/本地制图三文件 + 六分片红灯测试）、P4（适配器/地形/瓦片/FAISS）、P5（session_fork 等 Pi 面）——本波不越界。
