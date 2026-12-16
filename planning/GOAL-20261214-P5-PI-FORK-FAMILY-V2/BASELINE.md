# BASELINE — GOAL-20261214-P5-PI-FORK-FAMILY-V2

- 基线：origin/master `8e78987a1`（2026-12-14，实测未前移；开局 `git log` 复核）
- worktree：`../wt-20261214-p5`（分支 `zcode/p5-pi-fork-family-v2-20261214-8e78987a`）
- venv：worktree 内 `.venv`（Python 3.12.15；主仓 venv 与 origin/master lock 不一致 fastapi 0.167/0.168，故按协议新建并 `pip install -r requirements-dev.txt -c requirements.lock` 一次；uv==0.13.1 后补装用于 lockfile 对照）
- node_modules：worktree frontend 内 `pnpm install --frozen-lockfile`（与主仓 lock 相同，pnpm store 硬链接，2.2s）
- vendor/pi：`git submodule update --init`（gitlink `867444aa6` / v1.8.0 未动）
- 开局三读：
  - master log 首父 10 条实测（8e78987a1 顶）；CI run 49187163706（CI/CD Pipeline on master，15h pending 未出结论——按纪律不等）
  - open PR：`gh pr list` GraphQL 瞬时 EOF 一次（重试未再执行；issues 核查不受影响）；issues #2428（OPEN）/ #2429（OPEN）均未被关联修复 → 两个 WP4 工作包照做
  - 文档面：ADR-0342 全文 / 12-12 P5 planning 七件套 / session_fork.py 与 continuation_checkpoint.py 全文 / 检查点写入点（agent_pi_bridge.py:2639-2650 settle seam） / session_data 别名接口 / session_model_views.py 端点 / continuation-panel.tsx+测试 / j76 旅程写法 / 哨兵 §8–9 / 契约 §21 / ADR 编号规则
- 并行占用面核查：本分支 diff 不含 P1（迁移/工作流/atlas_jobs/routing.py/锁文件/CHANGELOG）、P2（prompt/portable_session）、P3（分片红灯测试 test_pi_bridge_leak.py / test_generated_files_journeys.py）、P4（数据访问/地形/瓦片/FAISS/GeoAI 前端）文件
