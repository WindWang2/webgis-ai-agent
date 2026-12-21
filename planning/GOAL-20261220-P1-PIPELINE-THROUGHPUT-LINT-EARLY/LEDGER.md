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
| 6 | WP7：静态核对脚本（BEFORE/AFTER 依赖图：19→20 jobs、无环、无悬空、needs kept9+added1/removed0）；DECISIONS（D0–D8 等价表/取舍）；MASTER_CI_STATUS 12-20/21 波节（实测必检名单 + 变更清单，修正占位时间戳为 00:02Z）；README CI 节（push R1,R3、夜间守卫、作业分层图）；PLAN/DEDUP_MATRIX/PR_BODY 落盘 | 验收契约 15 passed ×2 遍（143.0s/145.5s）；uvx ruff@0.16.8 与 .venv 0.17.6 双版本 exit 0；git diff --check exit 0；改动面 8 个仓库文件（提交时另有 3 份 planning 文档随 commit，账面以 git show 为准）零越 P2–P5 | ✅ | R7 |
| 7 | R7：分支已推送（610d2655c）；手动只读 dispatch run 50698905916 已触发（未输 APPLY；read-only report job 正确 skipped）；本地等口径只读分诊（4 活动/0 过期）与守卫实测（7 天 49 merged/0 丢失/exit 0）已取证。执行器离线（全账号 0 in_progress），dispatch 与头部运行同队列——PR body 如实披露 + 本地摘要代替 | gh run view 单次读取 ×3；无 --watch | ✅ | R8 review |
| 8 | R8 review 清偿（独立对抗 review：ACCEPT-AFTER-FIXES，P0×0/P1×1/P2×2/P3×3）：**P1-1** push 自动 R3 无事件域限定（同 sha 的 dispatch/schedule 排队运行会被「取消最新」误清）→ triage() 加 `r3_events` 白名单（缺省 None 向后兼容）+ CLI `--r3-events`（非法值退 2）+ push 车道 `--r3-events push` + 3 新单测 + 三处「无部署风险」表述改事件域论证；**P2-2** 两守卫步 `if: always()`；P3-4/5/6 顺手清偿 | triage 49 passed（+3）；reviewer 场景复现 stale=[2,4]→[]；治理 OK；双 YAML parse OK；ruff@0.16.8 全范围 exit 0 | ✅ | R9 |
| 9 | R9 全量重验 + 文档同步：DECISIONS D4 修订/D9/D10；REVIEW.md；PR_BODY（review 节回填、WP4/WP6 口径、改动清单、残余风险+落地条件）；README 措辞收紧 | 验收契约 15 passed ×3 遍（145.5/143.0/138.2s）；ruff 全范围 exit 0 | ✅ | R10 |
| 10 | R10：commit（610d2655c + 清偿 6b0e938b2）+ push + 创建 PR（见 PR_BODY） | git diff --check exit 0；**PR #2487 已创建未合并**（https://github.com/WindWang2/webgis-ai-agent/pull/2487）；dispatch run 50698905916 收尾时仍 queued（执行器离线，全账号 0 in_progress——PR body 已如实披露，本地等口径摘要已贴） | ✅ | 结束 |
