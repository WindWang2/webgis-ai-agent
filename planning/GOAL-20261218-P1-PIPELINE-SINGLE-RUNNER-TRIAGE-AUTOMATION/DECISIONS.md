# DECISIONS — GOAL-20261218-P1（WP2 流水线作业合并）

## 背景

run 49574512258（提交 `314a441f`，12-15 开始 / 12-17 结束，最近一次完整跑完的
CI/CD Pipeline）作业画像：**29 个 job 条目自身耗时合计 177 分钟，墙钟却用了
37.6 小时**——账号级执行器实际并发 ≈1，过期运行占队列 + job 数量多加剧排队。
其中 8 个轻量只读闸各自仅 0.2–3.4 分钟作业耗时（Validate Compose
Configuration 0.2、Deploy Transport Config Gate 0.2、Security Scan 1.1、
Code Quality Check 0.8、Dependency CVE Audit 0.9、Performance Budget Gate
2.5、DB Migration Gate 2.9、GIS Manifest Strict Gate 3.4），却各自重复一次
检出与依赖安装。

## 合并方案（8 闸 → 3 个 job，按「依赖安装面」分组）

| 合并后 job（key） | 吸收的原 job | 安装面 | timeout | release 语义 |
|---|---|---|---|---|
| `config-gates`（新建，显示名 Config Gates (Compose + Transport)） | compose-config + deploy-config | 零安装（纯 `docker compose config` / `nginx -t` / redis entrypoint smoke），共享 1 次检出 | 25 | 阻塞（两闸原均在 release-gate.needs） |
| `lint`（key 保留，显示名 Code Quality Check 不变） | lint + security + dependency-audit | 共享 pnpm/Node/Python setup + frontend pnpm install 1 次；bandit / pip-audit / uv 工具安装 | 45 | lint + bandit 阻塞；依赖审计三步 `continue-on-error: true` 维持原 non-blocking |
| `perf-budget-gate`（key 保留，显示名 Performance Budget Gate 不变） | gis-manifest-gate + perf-budget-gate + db-migrations | 共享 1 次全量安装（dev-req + httpx + coverage==7.17.1 + psycopg2-binary + zarr，三闸安装面并集）；PostGIS service container 随 db-migrations 迁入 | 45 | perf + db-migrations 阻塞；gis 两步 `continue-on-error: true` 维持其原「不在 release DAG」非阻塞身份 |

- 六个后端分片（test-backend matrix ×6 + test-backend-gate）、前端测试
  （test-frontend）、契约门（contract-gate）、制图闭环（cartography-smoke）、
  真实服务冒烟（real-services-smoke）保持独立（本目标边界）。
- `contract.yml` 无结构改动（单 job × Python 3.12/3.13 matrix；无法在不丢
  3.13 覆盖的前提下再并；本目标保留其所有权）。
- nightly 三 job（runtime-validator / nightly-matrix / order-randomization）
  的 `needs: [lint]` 因 key 保留而零改动。

## release-gate needs（12 → 9，语义等价）

```yaml
# 前: [lint, compose-config, test-backend-gate, test-frontend, security, test-perf,
#      cartography-smoke, deploy-config, db-migrations, real-services-smoke,
#      contract-gate, perf-budget-gate]
needs: [lint, config-gates, test-backend-gate, test-frontend, test-perf,
        cartography-smoke, real-services-smoke, contract-gate, perf-budget-gate]
```

- 被合并的阻塞闸失败 → 承载 job 红 → release-gate 跳过（skipped ≠ success）
  → build/deploy 不启动：与合并前逐闸等价。
- `dependency-audit`（三步）与 `gis-manifest-gate`（两步）原本就不在
  release-gate.needs；合并后以步骤级 `continue-on-error` 维持同一非阻塞语义
  （失败响亮标红该步骤并产生注解，但不改变承载 job 结论）。
- 语义权衡显式记录：gis 失败原会让 run 级结论变红（job 级红但不在 DAG），
  合并后 run 级绿、仅步骤红 + 注解。这是把 8 闸压进 3 job 的必然结果，
  判定命令逐字未变；若未来要恢复 run 级可见性，可给承载 job 加
  job 级聚合 step（超出本目标「语义不变」边界，不做）。
- 所有闸门的判定命令（ruff/mypy/bandit/pip-audit/uv compile/diff/
  nginx -t/compose config/run_budget.py/pytest 面/alembic/entrypoint）
  逐字保留，零判定逻辑变化。

## 预计节省（每条流水线 run）

- job 条目 29 → 24（24 个 job 定义 → 19 个）：单并发执行器上少 5 个排队槽位。
- 检出 8 → 3 次（省 5 次）。
- setup-python 8 → 3 次（省 5 次；security/dependency-audit/gis/db 各自的
  setup 被三个承载 job 共享）。
- 全量项目依赖安装 3 → 1 次（gis/perf-budget/db 各一次 → perf-budget-gate
  内共享一次，省 2 次，每次 2–4 分钟）；pnpm action-setup 2 → 1 次；
  frontend `pnpm install --frozen-lockfile` 保持 1 次（原 lint 已有，
  audit 的 `pnpm audit` 只吃 lockfile，不额外装依赖）。
- 作业耗时合计预计 177 → ~165 分钟量级（直接节省 ~8–12 分钟安装/检出开销）；
  更大的收益在墙钟：单并发执行器上 24 个条目的串行等待链更短，
  且头部提交的 run 更早抢到执行器（配合 WP3/WP4 的队列分诊）。

## 需要仓库设置侧同步的一次性动作（非本 PR 可达）

分支保护 required-check 按显示上下文名匹配。合并后：

- 消失的上下文名（需从 required 名单移除）：Validate Compose Configuration、
  Deploy Transport Config Gate、Security Scan、GIS Manifest Strict Gate、
  DB Migration Gate (PostGIS)、Dependency CVE Audit (non-blocking)
  （最后一项原为 informational，若未在名单则无需动）。
- 不变的上下文名：Code Quality Check、Performance Budget Gate、Backend Tests、
  Frontend Tests、API Contract Gate、Performance Regression Gate、
  Cartography & Harness Closed-Loop Gate、Real Services Smoke (PostGIS + Redis
  + Celery)、Release Gate。
- 新增的上下文名（需加入名单）：Config Gates (Compose + Transport)。

## 测试影响（全部实跑通过）

- `tests/test_ci_workflow_governance_contract.py`（8）+
  `tests/test_ci_release_gate_contract.py`（7）：15 passed。
- 钉住被并 job key 的三个契约测试按合并结构适配（意图不变）：
  - `tests/test_deploy_migration_wiring.py`：`db-migrations` → 合并 job
    `perf-budget-gate`（并新增「alembic 步骤不得 continue-on-error」断言，
    防止迁移门被静默放行）；
  - `tests/test_deploy_db_state.py`：bootstrap→alembic 顺序契约改查合并 job；
  - `tests/test_redis_entrypoint_runtime.py`：`deploy-config` → `config-gates`
    （needs + 步骤查找）。
- 其余引用 production.yml 的测试文件全量定向跑（18 个文件）：
  109 + 107 passed，0 失败。
