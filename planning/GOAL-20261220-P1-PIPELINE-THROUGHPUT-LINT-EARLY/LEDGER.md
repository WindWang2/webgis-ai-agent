# LEDGER — GOAL-20261220-P1 流水线依赖链提速（lint 前移）

基线：origin/master `345d3c4aa`（2026-12-20 23:04 +0800 合入 #2484；执行时实测无前移）。
worktree：`../wt-20261220-p1`，分支 `zcode/p1-pipeline-throughput-lint-early-20261220-345d3c4a`。

| 轮次 | 改动 | 验证结果 | 通过 | 下一步 |
|---|---|---|---|---|
| 0 | worktree + 三读（production.yml 全文、两份契约测试、ci-queue-triage.yml、守卫脚本、质量文档、12-18/12-19 planning） | origin/master 未前移；open PR/issue 均 0；必检名单实测 = Backend Tests / Frontend Tests / Code Quality Check / Security Scan（strict） | ✅ | WP1/WP2 |
| 1 | WP1 BASELINE.md（依赖分层表 + 两个 run 的实测启动序 + 判读：同层作业同刻整批派发，定义序≠调度序） | subagent 只读取证（gh jobs API） | ✅ | WP2 |
| 2 | WP2：ruff-quickcheck 独立快门作业放 jobs 首位（零 needs、timeout 10）；lint 移除 Install/Run Ruff 两步；release-gate needs 9→10（加 ruff-quickcheck）；test_ci_local_gate_contract 的 ruff 断言宿主 lint→ruff-quickcheck | yaml 解析 + 治理/发布门/本地门契约 29 passed | ✅ | WP3 |
| 3 | WP3：cartography-smoke 定义前移至镜像构建后（快门层分组）；迁移门 4 步迁入 real-services-smoke（postgis 复用）；perf-budget-gate 删 postgis service；适配 test_deploy_migration_wiring ×2 + test_deploy_db_state ×1（retarget 承载 job，断言意图不变） | 13 passed（迁移接线+real-services 接线）+ 58 passed（治理/发布门/本地门/覆盖率聚合） | ✅ | WP4 |
| 4 | WP4：方案①实施——分诊 push 路径 --rules R1 → R1,R3（同提交重复运行自动清理；R2 保守不变） | ci-queue-triage yaml 解析 + 治理 OK + triage 工具 46 passed | ✅ | WP6 |
| 5 | WP6：守卫接入夜间——triage-readonly-report（schedule）新增 guard 步骤（--days 7 --summary，无 actions:write 结构只读）；push guard 步骤触发面扩到 dispatch（手动只读可复核） | yaml 解析（4 步/4 步 if 正确）+ 治理 OK + 守卫脚本 17 passed + 本地实测守卫命令 exit 0（49 merged/0 丢失） | ✅ | WP7 |
