# BASELINE — 流水线依赖与时长取证（2026-12-20 夜，origin/master `345d3c4aa`）

> 取证口径：作业自身耗时 = completedAt − startedAt；排队等待 = startedAt − run.createdAt
> （**含依赖等待与 runner 排队，gh jobs API 无法拆分二者**）。
> 数据来源：gh runs/jobs API 单次读取（subagent 只读梳理，约 2026-12-20T23:47Z–23:52Z：
> 开局 `gh run list` 读数为 23:40Z，两个 subagent 在其后启动、各运行 2.5/3.6 分钟；
> 本文件初版把取证时间误记为 16:00Z 前后，12-21 续读时更正）。
> 本文是改前快照；改后各次头部读取与执行器诊断见 `docs/quality/MASTER_CI_STATUS.md`
> 12-20/21 波节（含 2026-12-21T10:00Z 续读：头部 run 入队 18h56m 仍 queued、
> 全账号 0 条 in_progress）。

## 1. 当前头部与在途运行（2026-12-20T15:04Z 入队起）

| 工作流 | run id | 提交 | 触发 | 状态（本波读取时） |
|---|---|---|---|---|
| CI/CD Pipeline | **50641360559** | `345d3c4aa` | push (#2484) | **queued 8h35m+**——master 的完整流水线自 12-13 起没有一次跑完 |
| CI/CD Pipeline | 50641343674 | p5 PR 分支 | pull_request | cancelled（27m33s，未抢到执行器即被并发组取消） |
| CI/CD Pipeline | 50639195319 | p7 PR 分支 | pull_request | cancelled（47m10s，同上） |
| CI/CD Pipeline | 50600881215 | p3 PR 分支 `a9e4b584` | pull_request | cancelled（**7h11m47s**：排队 7h07m 后 16 个首批 job 同刻派发，未执行任何步骤即被取消） |

## 2. 静态依赖图（改前，`345d3c4aa` 的 production.yml，19 个 job）

### 2.1 逐 job 属性表（按 YAML 定义顺序）

| # | job id | 显示名 | needs | if | timeout | services |
|---|---|---|---|---|---|---|
| 1 | docker-build-smoke | Independent Production Image Build | 无 | pull_request | 90 | 无 |
| 2 | config-gates | Config Gates (Compose + Transport) | 无 | — | 25 | 无 |
| 3 | lint | Code Quality Check | 无 | — | 45 | 无 |
| 4 | test-backend | Backend Tests (1–6) | 无 | — | 75 | 无（matrix ×6，fail-fast false） |
| 5 | test-backend-gate | Backend Tests | [test-backend] | always() | 10 | 无 |
| 6 | real-services-smoke | Real Services Smoke (PostGIS + Redis + Celery) | 无 | — | 45 | **postgis/postgis:15-3.4 + redis:7-alpine** |
| 7 | contract-gate | API Contract Gate | 无 | — | 30 | 无 |
| 8 | perf-budget-gate | Performance Budget Gate | 无 | — | 45 | **postgis/postgis:15-3.4**（含 DB 迁移门步骤） |
| 9 | test-perf | Performance Regression Gate | 无 | — | 45 | 无 |
| 10 | cartography-smoke | Cartography & Harness Closed-Loop Gate | 无 | — | 45 | redis:7-alpine |
| 11 | runtime-validator | Playwright Runtime Validator (nightly) | [lint] | schedule∥dispatch | 60 | 无 |
| 12 | nightly-matrix | Nightly Heavy Matrix | [lint] | schedule∥dispatch | 180 | redis:7-alpine |
| 13 | order-randomization | Seeded Test Order (nightly) | [lint] | schedule∥dispatch | 60 | redis:7-alpine |
| 14 | test-frontend | Frontend Tests | 无 | — | 75 | 无 |
| 15 | release-gate | Release Gate | 9 项（见 §4） | — | 5 | 无 |
| 16 | build | Build Docker Image | [release-gate] | — | 90 | 无 |
| 17 | preview | Deploy Preview | [build] | pull_request | 60 | 无 |
| 18 | deploy-prod | Deploy to Production | [build] | master push | 60 | 无 |
| 19 | rollback | Rollback Deployment | 无 | dispatch 三重确认 | 30 | 无 |

### 2.2 needs 深度分层

- **depth 0（11 个）**：docker-build-smoke, config-gates, lint, test-backend, real-services-smoke, contract-gate, perf-budget-gate, test-perf, cartography-smoke, test-frontend, rollback
- **depth 1（4 个）**：test-backend-gate ←test-backend；runtime-validator / nightly-matrix / order-randomization ←lint
- **depth 2（1 个）**：release-gate；**depth 3**：build；**depth 4**：preview、deploy-prod

**每条 run 拉起的 PostGIS 容器：2 个**（real-services-smoke 与 perf-budget-gate 各一个）；
**Ruff 在 lint job 内执行**，前面垫着 pnpm/Node/frontend install 等安装链。

## 3. 实证运行画像

### 3.1 run 50377399420（12-18 20:01Z，PR 分支，pre-WP2 结构，墙钟 4h52m41s，结论 failure）

实际启动序（剔除 skipped；括号内为该结构的 YAML 定义位次）：

| 启动序 | job（定义位次） | startedAt | 自身耗时 | 排队 |
|---|---|---|---|---|
| 1 | Independent Production Image Build (#1) | 20:02:13 | 20m35s | 1m01s |
| 2 | Deploy Transport Config Gate (#17) | 20:23:39 | 0m19s | 22m27s |
| 3 | GIS Manifest Strict Gate (#4) | 21:22:14 | 4m40s | 1h21m |
| 4 | Security Scan (#18) | 21:38:22 | 1m05s | 1h37m |
| 5 | Validate Compose Configuration (#2) | 21:49:03 | 0m14s | 1h47m |
| 6 | Code Quality Check / lint·Ruff (#3) | 21:49:23 | 1m05s | **1h48m** |
| 7 | Cartography & Harness Gate (#12) | 22:09:00 | 16m37s | **2h07m** |
| 8 | Frontend Tests (#16) | 22:31:22 | 7m45s | 2h30m |
| 9–13,15,18,20 | Backend Tests (1–6) | 22:37→00:19 | 18–36m | 2h35m–4h17m |
| 10 | Performance Budget Gate (#10) | 22:55:22 | 2m35s | 2h54m |
| 11 | API Contract Gate (#9) | 23:22:00 | 13m54s | 3h20m |
| 12 | Performance Regression Gate (#11) | 23:26:41 | 5m05s | 3h25m |
| 13 | Dependency CVE Audit (#19) | 23:41:23 | 0m34s | 3h40m |
| 18 | DB Migration Gate (#7) | 00:13:52 | 3m11s | **4h12m** |
| 19 | Real Services Smoke (#8) | 00:17:17 | 6m52s | **4h16m** |
| 21 | Backend Tests 聚合 (#6) | 00:53:48 | 0m04s | 4h52m |

### 3.2 run 50600881215（12-20 08:16Z，PR 分支，**当前 post-WP2 结构**，结论 cancelled）

run 排队 **7h07m** 后于 15:23:49Z 放行：**16 个首批（depth-0/无 needs）job 的
startedAt 全部精确等于同一秒 15:23:49Z**，零步骤执行即于 15:28 被取消；
依赖 job（test-backend-gate + nightly 三条）在首批结论后（15:28:11Z）才实例化。

### 3.3 判读（本波工程结论）

1. **同层（无 needs）作业是同刻整批派发的**；单执行器上实际启动先后由 runner
   队列动态决定，与 YAML 定义顺序、job 实例化顺序（databaseId）均不一致
   （12-18 run：定义 #17 的 deploy-config 第 2 个启动、定义 #2 的 compose-config
   第 5 个启动）。**只有 needs 边产生真实先后约束**。因此本波的「前移」类改动
   （ruff 独立作业放最前、cartography 分组前移）的收益机制不是调度优先级，而是：
   - **与 lint 安装链解耦**：ruff-quickcheck 一旦被派发，~2min 出结论（原 Ruff
     要垫 pnpm/Node/frontend install）；
   - **并行容量 ≥2 时**（或队列空窗时被先派发）快门层与镜像构建真实并发；
   - 减少排队条目与作业自身分钟数（服务复用、去重复安装）。
2. **服务容器重复拉起是确定性的浪费**：每条 run 两个 PostGIS 容器
   （real-services-smoke + perf-budget-gate 各一），迁移门步骤随
   perf-budget-gate 的安装面重复一次全量依赖安装。
3. 队列堵塞的既有解释是**过期运行占住单执行器**（12-17/18/19/20 四波 MASTER_CI_STATUS
   的口径）；本波 WP4 在不动并发治理不变量的前提下扩权 push 路径的自动分诊。
   **12-21 续读的保留意见**：只读接口显示仓库没有已注册的自托管 runner、历史 job 实际
   跑在 GitHub 托管 runner 上；且 12-21T10:00Z 队列里 18 条活动运行无一条命中 R1/R2/R3
   （见 MASTER_CI_STATUS「执行器诊断」）。「过期运行占道」至少不是此刻排队的成因；
   本波减少排队条目的改动，实际收益要在 runner 恢复分配之后才能度量。
