# DEDUP MATRIX — 与既有/并行工作的去重核查

核查时间：2026-12-20T23:40Z（开局；`gh pr list --state open` = 0，`gh issue list --state open` = 0）。
**续核（2026-12-21T10:05Z）**：开局后出现两个兄弟 PR，均为 12-20 夜并行 prompt 的产物——

| 兄弟 PR | 内容 | 与本波文件重叠 | 处置 |
|---|---|---|---|
| #2488（P2）`zcode/p2-head-green-derived-readiness-20261220-345d3c4a` | master 头部全绿验证（派生文件/锁文件新鲜度/债务基线/发布就绪度/CHANGELOG） | `docs/quality/MASTER_CI_STATUS.md`：两边都在文件末尾同一锚点后追加小节（#2488 +26 行） | 无语义冲突；**后合并的一方 rebase 时有纯文档文本冲突**，两节都保留（DECISIONS D11） |
| #2489（P3）`zcode/p3-public-api-batch2-closeout-20261220-345d3c4a` | 公开 API 第二批收口（38 文件） | 与本波 16 个文件零重叠 | 无 |

两个兄弟 PR 都不改 `.github/workflows/*`、`scripts/ci_queue_triage.py` 与本波适配的契约测试。

| 既有工作 | 内容 | 与本波关系 | 处置 |
|---|---|---|---|
| #2472 / 12-18 P1（WP2 八闸合并） | config-gates/lint/perf-budget-gate 三合并 job；release-gate needs 12→9 | 本波在其产物之上做 ruff 迁出与服务复用；不重复合并面 | 增量演进，注释互相引用 |
| #2480 / 12-19 P3（闸门失败归零） | D4 流水线时长画像 + 四条建议 | 本波就是建议 1–3 的实施（建议 4「分片不合并」遵守）；D4 建议的「并入 config-gates 层」改为独立作业（理由见 DECISIONS D1） | 采纳并留痕 |
| 12-18 P1 的 ci-queue-triage.yml（#2472 波交付） | push→R1 自动清理；dispatch R1/R2/R3；schedule 只读报告 | 本波 push 扩 R3 + schedule 加守卫 + push 守卫扩 dispatch；cron、权限分层、APPLY 确认模式全部保留 | 增量演进 |
| 12-19 P4 的 check_merged_prs_on_master.py | 守卫脚本 + push 接线 | 本波零脚本改动（默认窗口已是 7 天），只接线 schedule | 仅接线 |
| MASTER_CI_STATUS 12-19 波 WP5 节 | 首次必检名单核对（Security Scan 已消失） | 本波复核同一结论 + 本波移动面的显示名影响 + 管理员清单更新 | 更新而非重写 |
| tests/test_deploy_migration_wiring.py、test_deploy_db_state.py | 迁移门接线契约（12-18 波适配过） | 本波承载 job retarget（断言意图逐字保留） | 有先例的必要适配 |

**并行 prompt 占用面零触碰核查**：`git diff --name-only origin/master...HEAD`
= production.yml、ci-queue-triage.yml、tests/test_ci_local_gate_contract.py、
tests/test_deploy_db_state.py、tests/test_deploy_migration_wiring.py、
docs/quality/{MASTER_CI_STATUS,README}.md、planning/ 本波目录——
P2（派生文件/requirements.lock/CHANGELOG/.goal-loop-ledger.md）、P3（app/tools、
gis、storymap、frontend components）、P4（python_exec/工作台前端）、P5（通知面）
**零命中**。
