# PLAN — GOAL-20261220-P1 流水线依赖链提速

目标：让 master 的流水线在单并发执行器上真正跑得完。七个工作包顺序完成，
goal-loop 纪律（读账本 → 单一改动 → 亲自验证 → 记账）。

## 工作包 → 轮次映射

| WP | 内容 | 关键决策 | 轮次 |
|---|---|---|---|
| WP1 现状取证 | BASELINE.md：依赖分层表 + run 50377399420/50600881215 实测启动序 | **D0：同层 job 同刻整批派发，定义序≠调度序（实证）**——后续全部「前移」的收益口径据此校准 | R1 |
| WP2 lint 前移 | ruff-quickcheck 独立快门作业（jobs 首位、零 needs、timeout 10）；lint 删 Ruff 两步；release-gate needs +ruff-quickcheck | 迁出而非双份执行（省执行器分钟）；ci-local 对齐契约钉住 | R2 |
| WP3 并行与服务复用 | cartography-smoke 前移至快门层；DB 迁移门 4 步迁入 real-services-smoke；perf-budget-gate 删 postgis service | 迁移门方向（非反向）爆炸半径 3 vs ~10；needs 字面不变；迁移必须先于冒烟（bootstrap 要求全新受管库） | R3 |
| WP4 push 并发分组 | 分诊 push 路径 --rules R1→R1,R3 | 方案①（R3 无头部竞态 + 在途保护）优于方案②（新增作业占执行器、可见性已有两个只读面）；R2 维持人工 | R4 |
| WP5 必检名单 | 只读核对 + MASTER_CI_STATUS 新节 + PR body | Security Scan 移除；Ruff Quick Check 可选新增；显示名零变化 | R6 |
| WP6 守卫接入夜间 | triage-readonly-report（schedule）新增 guard 步骤（--days 7 --summary）；push guard 扩到 dispatch | 复用既有 03:23 UTC cron，不新增作业 | R5 |
| WP7 治理与契约 | 两份契约测试 ×2 遍；静态核对（无环/悬空/上游等价表）；README CI 节 | DECISIONS D6 等价核对表 | R6 |

## 验证矩阵（每轮亲自跑）

- `python tests/test_ci_workflow_governance_contract.py`（__main__ 快口径）
- `pytest tests/test_ci_workflow_governance_contract.py tests/test_ci_release_gate_contract.py -q`（验收命令，跑两遍）
- 迁移接线：`pytest tests/test_deploy_migration_wiring.py::test_ci_* tests/test_deploy_db_state.py::test_real_postgis_* tests/test_real_services_ci_wiring.py -q`
- `uvx ruff@0.16.8 check app/ tests/ scripts/ main.py manage.py`（CI 钉版口径）
- `git diff --check origin/master...HEAD`；`git diff --name-only` 所有权核对
- 守卫与分诊实测：本地只读跑 `check_merged_prs_on_master.py --days 7` 与
  `ci_queue_triage.py --rules R1,R2,R3`；workflow_dispatch 只读触发一次（run 50698905916）

## 风险与回滚

- 单 commit 交付（610d2655c），revert 即全量回滚；无 schema/API/DB/flag 变化。
- 迁移门语义风险已核实（PG 用例与迁移先行的兼容性，见 DECISIONS D3）；
  上线后首个 master push run 是端到端验证点（不等 CI，PR body 如实披露）。
