# BASELINE ｜ GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS

- 基线：origin/master `55aff956c`（2026-12-12，#2415 合并后）
- 证据 run：48934269115（CI/CD Pipeline，`ec60e6d2`）与 48934269141（contract，`ec60e6d2`）；头部 run 48978386748 检查时 pending（按协议不等待）。补充证据：48978349469（contract，`777109433`，#2414 合并后）——同型失败，用于交叉确认。
- 已核对事实（任务书）与本波实测差异：
  - WP2（Ruff F601 `local_yearbook.py:887`）在基线内已被 `fa0a010c4`（#2414 成员）预先修复——本波以 `ruff check` 实测验证为口径，无新改动。
  - WP3（前端 TS2339 `renderer.test.ts:41/:63`）在基线内已被 `3dd71c98d`（#2415 成员）预先修复（MapMock 交叉类型显式成员声明）——本波以 `pnpm run typecheck` / `vitest` 实测验证，无新改动。
  - WP4/WP5 的根因与任务书假设不同：见 DECISIONS D2/D3。
- 环境口径：本机无 docker/PostGIS 服务端（仅 psql 客户端），WP1 采用 SQLite 全链 + SQL 逐条审计 + `not_run` 如实披露；Python 3.12 venv（与 CI 一致）；前端 pnpm --frozen-lockfile。
