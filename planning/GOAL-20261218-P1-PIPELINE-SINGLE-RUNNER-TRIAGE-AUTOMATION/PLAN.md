# PLAN — GOAL-20261218-P1

八个工作包顺序执行；每包一轮「读账 → 单一改动 → 亲自验证 → 记账」。

| WP | 内容 | 主要落点 | 验证 |
|---|---|---|---|
| WP1 | 头部验证落盘 | `docs/quality/MASTER_CI_STATUS.md` 追加 12-18/19 波节（不改历史）；PR 前补第二次重读行 | 单次 `gh run view`，数据可复核 |
| WP2 | 流水线作业合并 | `production.yml`：8 轻量只读闸 → 3 个 job（`config-gates` 新建；`lint` 吞 security+dependency-audit；`perf-budget-gate` 吞 gis-manifest+db-migrations 并接管 PostGIS service）；release-gate needs 12→9；`contract.yml` 不需结构改动（单 job matrix，仅保留所有权） | `pytest tests/test_ci_workflow_governance_contract.py tests/test_ci_release_gate_contract.py -q` + 仓库内其余引用 production.yml 的契约测试定向跑 |
| WP3 | 分诊工具加固 | `scripts/ci_queue_triage.py`：`_gh_text_retrying`（≤5 次指数退避，只包读调用；cancel 不自动重试）、`_gh_json` 包 JSONDecodeError、`cancel_with_landing_check`（常规取消未落地→force-cancel 回退，仅建议清单内） | `pytest tests/test_ci_queue_triage.py -q`（新增重试/回退/守卫用例） |
| WP4 | 分诊自动化工作流 | 新增 `.github/workflows/ci-queue-triage.yml`（push→R1+apply；dispatch→可选规则+显式确认；schedule→只读写 GITHUB_STEP_SUMMARY）；工具加 `--rules`；R2/R3 不得取消含进行中作业的运行（triage 增加 protected 集合门控） | 治理契约测试 + YAML 可解析 + 手动只读触发一次取摘要 |
| WP5 | 派生文件对齐 | `python scripts/refresh_derived_artifacts.py --check`；`python scripts/check_generated_staleness.py --update` 后裸跑复核（脚本无 --check 旗标，裸跑即检查模式）；QUALITY_MANIFEST 过期项（master 实测）一并按工具口径处理 | 两 `--check` 退出码 0；diff 只加性 |
| WP6 | 六项静态/依赖检查 | 结果回填 BASELINE.md；就地修只做注解/收窄且不越界 | 各退出码贴表 |
| WP7 | CHANGELOG 0.1.17 | `## [0.1.17] - 2026-12-18`，收录 `b828b3f90..origin/master` 全部 first-parent 合并（#2463–#2468、#2462、#2469、#2471 共 9 个，按主题分组） | 条目数 = `git log --merges --first-parent b828b3f90..origin/master --oneline | wc -l`（贴两数） |
| WP8 | 台账补账 | `.goal-loop-ledger.md` 追加 12-17 波六条完结行（只追加） | diff 只有追加 |

收尾：独立 review（只读 subagent）→ 重读头部运行补 MASTER_CI_STATUS 第二行 →
rebase origin/master → push → PR（body 按 docs/dev/pr-body-template.md）。
全程不合并 PR、不等线上 CI、单条命令 10 分钟超时、并行度 ≤2。

## 基线前移处理记录

- 任务书基线 `e0d31b89` → 实际 `fe917e044`（#2469 信任边界、#2471 SSRF hotfix
  在启动窗口内合并）。变更影响：
  - WP1 三条头部运行改读 `fe917e044`（并对照记录 `e0d31b899`）。
  - WP7 CHANGELOG 区间 `b828b3f90..origin/master` 从 7 个合并增至 9 个
    （#2469、#2471 计入）。
  - 文件占用面新增两条红线：#2469/#2471 引入/修改的文件归 P3，本波零改动
    （含 ruff DTZ001 所在 `tests/unit/test_job_stale_heartbeat_fence.py`）。
