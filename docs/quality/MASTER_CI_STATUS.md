# MASTER CI STATUS — master 头部验证结果落盘（12-17 P1 波）

> 目的：master 的 CI/CD Pipeline 自 12-13 以来没有一次完整跑完（账号级执行器
> 实际并发约 1，过期运行占住队列），门禁结论不可信。本文件按波次落盘
> **origin/master 头部提交**的验证运行结论（run id、提交、读取时间、各 job
> 结论、失败步骤与首批错误行）；运行仍在排队/进行中时如实标注「未完成」，
> 后续轮次再次读取并追加记录，不做后台监视、不使用 `gh pr checks --watch`。
> 队列治理工具见 `scripts/ci_queue_triage.py`（用法见本目录 README）。

## 基线

- **origin/master 头部**：`b828b3f904d042294cdb510bf13ff3ad5c567433`
  （Merge PR #2461 qa 视觉闭环 V2，2026-12-16T08:46Z）
- 本文件覆盖的头部运行（任务书指定）：
  - CI/CD Pipeline（production.yml，push）run **49756620547**
  - quality-e2e（schedule）run **49809795630**
- 补充对照：contract（contract.yml，push）run **49756620371**——同一提交，
  已完成，结论 **success**（12-17 读取；27h14m56s 跑完）。

## 读取记录

| 轮次 | 读取时间（UTC） | run 49756620547 | run 49809795630 |
|---|---|---|---|
| 第 1 次 | 2026-12-17T16:20Z | **未完成**（status=queued） | **未完成**（status=queued） |
| 第 2 次 | 2026-12-17T17:06Z | **未完成**（status=queued） | **未完成**（status=queued） |
| 第 3 次 | 2026-12-18T01:34Z | **未完成**（status=queued） | **未完成**（status=queued） |

### 队列治理落地记录（第 3 次读取前后）

- 第 1 次 `--apply`（2026-12-17T17:22Z）对 5 条 R1 过期运行执行常规 `gh run cancel`：1 条
  （run 49745866409，PR #2461 分支）32 分钟后落地 completed/cancelled；**其余 4 条
  常规 cancel 被 API 接受但未落地**——run 的 25 个 job 里 24 个已 cancelled，唯独
  `Backend Tests` job（queued，started_at 12-17T14:22:48Z）卡死拖住 run 状态
  （12-18T01:34Z 复核仍 queued，复跑 --apply 仍只更新 updatedAt）。
- 2026-12-18T01:37–01:38Z 对 4 条逐一调用 GitHub **force-cancel** 端点
  （`POST /repos/{owner}/{repo}/actions/runs/{id}/force-cancel`）→ 全部 10 秒内
  落地 completed/cancelled。
- 清理后只读分诊复核（2026-12-18T01:40Z）：**建议清单为空**——13 条活动运行全部
  是保留项（头部 2 条 + open PR #2462 三条 + 本波 PR #2463 五条 + 并行 P6 PR 四条）。
- 运维提示（已写入本目录 README）：常规 cancel 未落地（run 仍 queued、updatedAt
  变化但残留 queued job）时，用 `gh api -X POST repos/{owner}/{repo}/actions/runs/<id>/force-cancel`。

## run 49756620547 — CI/CD Pipeline（push @ b828b3f9）

- **结论：未完成**（第 1 次读取时 status=queued，自 2026-12-16T08:46:11Z 创建
  已排队 31h+，未开始执行）。
- 各 job 结论（第 1 次读取，gh run view）：

  | job | 状态 | 结论 |
  |---|---|---|
  | Backend Tests | queued | （未开始） |
  | Code Quality Check / Deploy Transport Config Gate / Performance Budget Gate / API Contract Gate / GIS Manifest Strict Gate / DB Migration Gate (PostGIS) / Security Scan / Real Services Smoke / Validate Compose Configuration / Frontend Tests / Dependency CVE Audit / Performance Regression Gate / Cartography & Harness Closed-Loop Gate / Backend Tests (1–6) / Nightly Heavy Matrix / Playwright Runtime Validator / Seeded Test Order | completed | **cancelled**（并发组/队列治理取消，非测试失败） |
  | Rollback Deployment / Independent Production Image Build | completed | skipped（依赖 job 未成功） |

- **失败步骤与首批错误行：无**——运行尚未开始执行，没有产生任何失败步骤
  或错误日志行。这是队列堵塞（而非代码问题）的直接证据：同一提交的
  contract run 49756620371 已独立跑完且 **success**。

## run 49809795630 — quality-e2e（schedule @ b828b3f9）

- **结论：未完成**（第 1 次读取时 status=queued，2026-12-16T13:38:19Z 创建）。
- 各 job 结论（第 1 次读取）：Performance budget gate / Real lane docker gate /
  Journey smoke (mock, @smoke) / Chaos smoke (compose stack, nightly) 全部
  **queued（未开始）**。
- **失败步骤与首批错误行：无**——同上，运行尚未开始执行。

## 判读

- 两条头部运行在第 1、2 次读取时均「未完成」≠ master 红灯；是**队列容量问题**：
  12-15 波 + #2461 合并产生的一批已合并 PR 分支运行（R1 过期）占住了约 1 个
  并发的执行器。分诊工具（`scripts/ci_queue_triage.py`）对此批运行的建议
  清单已记录在本波 PR body，`--apply` 取消后队列**预期**让位给头部运行
  （本文件不做预测性断言，实际让位结果由后续波次重读时如实记录）。
- 本文件的「未完成」记录在后续波次重读时更新：头部运行一旦跑完，把各 job
  结论、失败步骤与首批错误行补进上表（新增行，不改写历史记录）。

---

# 12-18/19 波（P1 流水线目标）读取记录

> 2026-12-18T16:52Z 首次读取。基线头部已从 `b828b3f9` 前移两次：
> `e0d31b899`（#2469 信任边界修复，2026-12-18T15:41Z 入队）→
> `fe917e0448215ec6ab0eb578fcb69e9ecb71db50`（#2471 World Bank SSRF hotfix，
> 2026-12-18T15:55Z 入队，当前头部）。队列治理（force-cancel 回退）12-17 夜
> 已落地，本波读取时队列仅剩头部两条运行在排队。

## 本波头部运行清单（三条）

| 工作流 | run id | 提交 | 触发 | 读取时间（UTC） | 结论 |
|---|---|---|---|---|---|
| CI/CD Pipeline | **50331978664** | `fe917e044` | push (#2471) | 2026-12-18T16:52Z | **未完成**（status=pending，入队 57 分钟仍无 runner，0 个 job 已物化） |
| contract | **50331978771** | `fe917e044` | push (#2471) | 2026-12-18T16:52Z | **未完成**（status=queued；contract (3.12)、contract (3.13) 两 job 均 queued） |
| quality-e2e | （master push 不触发本工作流） | — | — | 2026-12-18T16:52Z | 同一变更的 PR 运行 **50331933322**（分支 hotfix/restore-worldbank-boundary-ssrf-20261218）已跑完，结论 **success**（37m23s） |

### 第 2 次读取（2026-12-18T17:39Z，本波 PR 收尾前）

| 工作流 | run id | 提交 | 结论（本次读取） |
|---|---|---|---|
| contract | 50331978771 | `fe917e044` | **success**（completed；与下表 #2469 contract 成功连续第二次绿灯） |
| CI/CD Pipeline | 50331978664 | `fe917e044` | **未完成**（status=queued；21 个 job 全部 queued 未抢到执行器，入队 1h44m） |
| CI/CD Pipeline（对照） | 50329322021 | `e0d31b899` | **failure**（completed 终局；失败集见下节，与首读一致） |

- 判读补记：头部 contract 已绿而 Pipeline 21 个 job 连 checkout 都未开始
  ——单并发执行器被前一提交的 Pipeline（50329322021）占满整段窗口；
  本波把轻量闸 8→3 合并（29→24 job 条目）正是为了缩短这条串行链。
  #2469 的遗留分支运行（run 50331933329，PR #2471 hotfix 分支）在
  12-19 只读分诊实测中被 R1 正确命中（见本波 PR body 摘要）。

补充对照（前一头部 `e0d31b899`，#2469）：

| 工作流 | run id | 读取时间（UTC） | 结论 |
|---|---|---|---|
| CI/CD Pipeline | **50329322021** | 2026-12-18T16:52Z | **未完成**（run 级仍 queued，但 13 个 job 已执行完，见下） |
| contract | **50329322086** | 2026-12-18T16:52Z | **success**（contract (3.12)、contract (3.13) 均成功） |

## run 50329322021 — CI/CD Pipeline（push @ e0d31b899，#2469）

- **结论：未完成**（run 级 status=queued；部分 job 已抢到执行器跑完——
  这是单并发执行器下 run 级状态与 job 级进度脱节的直接证据）。
- 各 job 结论（2026-12-18T16:52Z，gh run view）：

  | job | 结论 |
  |---|---|
  | DB Migration Gate (PostGIS) / Validate Compose Configuration / API Contract Gate / GIS Manifest Strict Gate / Security Scan / Real Services Smoke (PostGIS + Redis + Celery) | success |
  | Code Quality Check | **failure**（失败步骤 Run Ruff Check） |
  | Backend Tests (2) (3) (4) (5) (6) | **failure**（失败步骤 Run Tests with Coverage） |
  | Cartography & Harness Closed-Loop Gate | **failure**（失败步骤 Run Cartography & Harness Closed-Loop Smoke） |
  | Backend Tests (1) / Deploy Transport Config Gate / Performance Regression Gate / Frontend Tests / Dependency CVE Audit (non-blocking) / Performance Budget Gate | queued（未开始） |
  | Independent Production Image Build / Rollback Deployment / Playwright Runtime Validator (nightly) / Seeded Test Order (nightly) / Nightly Heavy Matrix | skipped |

- **失败步骤与首批错误行**（run 未跑完，`gh run view --log` 不可用；
  以下经 jobs API 部分日志提取）：
  - Code Quality Check（Run Ruff Check）：
    `tests/unit/test_job_stale_heartbeat_fence.py:36:14: DTZ001 datetime.datetime() called without a tzinfo argument`
    ——该文件由 #2469 引入，归并行 P3 修复面，本波不修。
  - Backend Tests (2)（Run Tests with Coverage，首批 4 条）：
    `FAILED tests/unit/gis/test_platform_capabilities.py::test_platform_capability_thematic_cartography`（断言不等）、
    `FAILED tests/quality/test_quality_manifest_gate.py::test_committed_manifest_is_current`（QUALITY_MANIFEST.md 过期）、
    `FAILED tests/quality/test_chaos_v3.py::test_worker_loss_sweeps_and_allows_retry`（`_hyper_stale_find() got an unexpected keyword argument 'cutoff'`）、
    `FAILED tests/unit/python_exec/test_runs_sandbox_e2e.py::test_cancel_interrupts_real_process_and_keeps_partial_output`（`PYTHON_RUN_CANCEL_UNREAPED != PYTHON_RUN_CANCELLED`）。
  - Cartography & Harness Closed-Loop Gate：
    `FAILED tests/cartography/atlas_batch/test_atlas_flagship_12_districts.py::test_flagship_12_district_atlas`（第 2 页缺页号）。
  - Backend Tests (3)–(6) 的失败步骤同名（Run Tests with Coverage），
    日志提取留给 run 跑完后的后续波次，避免在 run 进行中反复拉全量日志。

## 判读（本波）

- 头部两条运行（`fe917e044`）入队 57 分钟仍未抢到执行器，与 12-17 波
  「run 级 queued 31h+」同型：**容量问题依旧**。本波把 8 个轻量只读闸合并
  为 3 个 job（见本波 PR 的 DECISIONS.md），直接减少排队 job 数与重复
  检出/安装次数。
- `e0d31b899` 已执行 job 中的失败项（ruff DTZ001、Backend Tests 残余、
  制图闭环）分别归并行 P3（#2469 引入文件）、P2（分片残余）、P4（制图面），
  本波只记录不处理；QUALITY_MANIFEST.md 过期项按派生文件对齐（WP5）
  用既有刷新工具处理。

---

# 12-19/20 波（P1 门禁收尾目标）读取记录

> 2026-12-19T13:33Z（gh run list）与 13:41Z（gh run view）两次单次读取（无 --watch、无后台监视）。
> 基线头部 `d8cd41025`（Merge PR #2476 数据访问契约与 PMTiles，
> 2026-12-19T11:04Z = 19:04 +0800 合入）。此前 12-18 波六条（#2472–#2477）与热修 #2471 已全部合并，
> 其运行被队首新推送取代/取消（见 `gh run list`：#2477 及更早的
> Pipeline/contract/triage 运行均为 completed/cancelled——R1 过期清理语义，
> 非测试失败）。

## 本波头部运行清单（三条，任务书指定）

| 工作流 | run id | 提交 | 触发 | 读取时间（UTC） | 结论（两次读取一致） |
|---|---|---|---|---|---|
| CI/CD Pipeline | **50479554343** | `d8cd41025` | push (#2476) | 2026-12-19T13:41Z | **未完成**（入队 2h37m；14 个 job 物化后全部仍 queued/in-progress，`Independent Production Image Build` 与 `Rollback Deployment` skipped——依赖 job 未成功，符合预期） |
| contract | **50479554289** | `d8cd41025` | push (#2476) | 2026-12-19T13:41Z | **未完成**（contract (3.12)、contract (3.13) 均 queued） |
| CI Queue Triage | **50479554390** | `d8cd41025` | push (#2476) | 2026-12-19T13:41Z | **未完成**（guarded job queued；read-only report job 非 push 触发面，skipped） |

- **失败步骤与首批错误行：无**——三条运行均未开始执行（排队），没有产生
  任何失败步骤或错误日志行。
- 判读：job 条目已从上一头部的 21 降到 16（8 轻闸 → 3 合并 job 的效果），
  但账号级执行器仍单并发，头部运行入队 2.5h+ 未抢到执行器——容量问题
  未解，与 12-17/12-18 两波同型。本波如实记录，后续波次继续单次重读。

## 必检名单变更清单（WP5，给仓库管理员）

只读接口实测（2026-12-19T13:43Z）：
`gh api repos/{owner}/{repo}/branches/master/protection/required_status_checks`
→ `["Backend Tests", "Frontend Tests", "Code Quality Check", "Security Scan"]`。

与 production.yml 当前作业显示名逐项对照：

| 必检名 | 现状 | 处置建议 |
|---|---|---|
| Backend Tests | **仍匹配**——聚合 job `test-backend-gate`（显示名 `Backend Tests`）复现该上下文名（#2472 后设计如此，shards 显示名带分片号） | 无需动 |
| Frontend Tests | **仍匹配**——`test-frontend` | 无需动 |
| Code Quality Check | **仍匹配**——`lint`（key 变了，显示名没变） | 无需动 |
| **Security Scan** | **已消失**——#2472 把 bandit 并为 `lint`（Code Quality Check）作业内的步骤（`Run Bandit Security Scan`），不再有同名上下文。后果：每个 PR 的该项必检永远等待，近期合并全靠管理员权限绕过 | **从必检名单移除**（bandit 仍是 Code Quality Check 作业的阻塞步骤，语义不丢失） |

建议新增（可选，非必检修复面）：

| 建议加入的作业显示名 | 理由 |
|---|---|
| Config Gates (Compose + Transport) | #2472 新建的阻塞闸（吸收原 Validate Compose Configuration + Deploy Transport Config Gate；两者原本都不在必检名单）。在 release-gate.needs 阻塞链上，若希望分支保护独立表达可加入；不加则由 Release Gate 间接承载 |

同批消失但**不在**必检名单、无需处理的上下文名：Validate Compose
Configuration、Deploy Transport Config Gate、GIS Manifest Strict Gate、
DB Migration Gate (PostGIS)、Dependency CVE Audit (non-blocking)
（与 12-18 P1 波 DECISIONS「P1-1」清单一致；本波为只读核对 + 落盘，
**不修改仓库设置**）。

---

# 12-20/21 波（P1 流水线依赖链提速）读取记录 + 必检名单变更清单

> 三次单次读取（无 --watch、无后台监视）：2026-12-20T23:40Z（开局；按
> `gh run list` 对头部 run 的 elapsed 8h35m 反推——本节初版误记为 16:05Z，
> 续读时更正）、2026-12-21T00:02Z（收尾）、2026-12-21T10:00Z（续读）。基线
> 头部 `345d3c4aa`（Merge PR #2484，2026-12-20T15:04Z = 23:04 +0800 合入）。

## 本波头部运行读取

| 工作流 | run id | 提交 | 触发 | 读取时间（UTC） | 结论 |
|---|---|---|---|---|---|
| CI/CD Pipeline | **50641360559** | `345d3c4aa` | push (#2484) | 2026-12-20T23:40Z（开局） | **未完成**（status=queued；入队 8h35m，0 个 job 已执行） |
| 同上 | 同上 | 同上 | 同上 | 2026-12-21T00:02Z（收尾） | **未完成**（status=queued；16 job 物化、14 queued；入队 8h57m，未被分配 runner） |
| 同上 | 同上 | 同上 | 同上 | 2026-12-21T10:00Z（续读） | **未完成**（status=queued；16 job：14 queued + 2 completed(skipped)、0 in_progress；入队 18h56m，未被分配 runner） |

- **失败步骤与首批错误行：无**——运行未开始执行，未产生失败步骤或错误日志行。
- 排队形态与 12-17/18/19 三波同型；**成因见下方「执行器诊断」**——此前各波
  （含本节初版）的「单并发执行器/容量」口径与 12-21 的接口读数不符。
- 本波 PR 分支运行对照：p3 分支 run 50600881215 排队 7h07m 后 16 个首批 job
  于 15:23:49Z **同刻整批派发**（startedAt 同一秒），未执行任何步骤即被取消
  ——同层 job 无定义序调度语义的实证，写入本波 BASELINE/DECISIONS。

### 续读（2026-12-21T10:00–10:09Z，单次只读读取）

- 头部三条 push 运行（Pipeline 50641360559 / contract 50641360657 / Triage
  50641360529）仍全部 queued；本波手动只读 dispatch run **50698905916**
  （00:09Z 触发）同样 queued 9h51m——**该 run 的作业摘要尚不存在**（一步未
  执行），PR #2487 body 贴的是本地等口径只读输出。
- 活动运行 18 条（Pipeline 8 / contract 4 / quality-e2e 4 / Triage 2）：15 条
  queued + 3 条 pending，**全账号 0 条 in_progress**；只读分诊
  `--rules R1,R2,R3` 建议清单为空（现有三条规则都不命中，全部保留）。
- **3 条 pending 是三个开放 PR（#2487/#2488/#2489）各自最新提交的 Pipeline
  运行，卡在同分支已被取代的旧提交运行之后**（如 #2487：50701204321@`fda196f2c`
  pending，50701169206@`6b0e938b2` queued）。PR 并发组的 cancel-in-progress 只在
  旧运行进入 in_progress 后才触发；runner 不来，旧运行既不被取消也不放行新的。
  这类「同分支、旧 SHA、PR 仍开放」的运行 R1/R2/R3 都不命中——是后续波次的
  规则候选（本波不扩规则面）。
- 合并完整性守卫（schedule 步骤同命令，10:05:55Z）：最近 7 天 merged 46 条、
  丢失 0、退出码 0（窗口滚动，较开局少 3 条）。

### 执行器诊断（同一窗口，只读接口；更正此前「单并发自托管执行器」口径）

| 读数 | 结果 |
|---|---|
| `gh api repos/{owner}/{repo}/actions/runners` | `total_count = 0`——仓库没有任何已注册的自托管 runner；owner 是用户账号（`/orgs/...` 404） |
| 历史 job 的实际执行者（run 50377399420 的 jobs API） | `runner_group_name = "GitHub Actions"`、`runner_name = "GitHub Actions 10000748xx"`、`labels = ["ubuntu-latest"]`——**GitHub 托管 runner** |
| 排队中 job 的请求面（run 50641360559） | `labels = ["ubuntu-latest"]`、`runner_name`/`runner_group_name` 为空——在等 GitHub 托管 runner |
| 仓库可见性 / GitHub 状态页 | public；Actions = operational（10:02Z） |
| 账号 12 月 Actions 用量（`users/{user}/settings/billing/usage/summary`） | linux 237,862 分钟、windows 170,083 分钟、macOS 16,952 分钟；public 仓库折扣后净额 0 |

- **结论边界**：本波开局与收尾时写的「执行器离线」是从「0 条 in_progress」
  推出来的，没有接口证据。续读取证表明：至少此刻没有自托管 runner 在承接
  本仓库的作业，job 请求的是 GitHub 托管 `ubuntu-latest`，却约 19 小时未被
  分配。此前各波文档的「账号级自托管执行器并发≈1」与这组读数不符，建议
  后续波次先复核该前提再决定吞吐策略。
- **原因在账号/平台侧，仓库接口看不到**：账号级限流是可能解释之一（用量读数
  很大），**但这是假设，无法从 API 证实**。workflow 文件的改动能减少 runner
  分钟与排队条目，解决不了「不分配 runner」——这一项需要账号所有者查看账号
  的 Actions 用量/限制页，或联系 GitHub 支持。

## 必检名单变更清单（WP5，给仓库管理员；只读核对，不修改仓库设置）

只读接口实测两次，结果一致（开局 ≈2026-12-20T23:45Z，未单独记时；续读
2026-12-21T10:05:50Z）：
`gh api repos/{owner}/{repo}/branches/master/protection/required_status_checks`
→ `{"strict": true, "contexts": ["Backend Tests", "Frontend Tests", "Code Quality Check", "Security Scan"]}`。

### 与本波改后流水线作业显示名逐项对照

| 必检名 | 现状 | 处置建议 |
|---|---|---|
| Backend Tests | **仍匹配**——聚合 job `test-backend-gate`（显示名 `Backend Tests`） | 无需动 |
| Frontend Tests | **仍匹配**——`test-frontend` | 无需动 |
| Code Quality Check | **仍匹配**——`lint`（本波 Ruff 步骤迁出为独立作业，lint 显示名未变，mypy/ESLint/bandit/各完整性门仍在其中） | 无需动 |
| **Security Scan** | **已消失**（12-18/19 波已核对过，本波复核确认）——bandit 自 #2472 起是 `lint`（Code Quality Check）作业内的阻塞步骤（`Run Bandit Security Scan`），不再有同名上下文。后果：每个 PR 的该项必检永远等待，近期合并全靠管理员权限绕过 | **从必检名单移除**（bandit 语义不丢失：仍是 Code Quality Check 的阻塞步骤，且在 release-gate.needs 阻塞链上） |

### 本波作业移动对显示名的影响（WP3/WP2）

| 变化 | 显示名影响 | 必检动作 |
|---|---|---|
| Ruff 迁出为独立作业 `ruff-quickcheck` | 新上下文 **Ruff Quick Check** 出现在 PR/分支检查列表；`Code Quality Check` 不变 | 无必检动作。可选：若希望 Ruff 在分支保护层独立表达，把 `Ruff Quick Check` 加入名单；不加则由 Release Gate 阻塞链承载（ruff-quickcheck 在 release-gate.needs，Ruff 红即发布链红） |
| 制图闸门前移至快门层分组 | `Cartography & Harness Closed-Loop Gate` 不变（仅定义位置移动，零语义变化） | 无 |
| 迁移门 4 步迁入 real-services-smoke | `Real Services Smoke (PostGIS + Redis + Celery)` 与 `Performance Budget Gate` 两个显示名均不变（步骤搬家，承载 job 键与显示名都不变） | 无 |
| 分诊 push 路径 R1→R1,R3（`--r3-events push`）、守卫接入夜间 | 不产生任何检查上下文（ci-queue-triage 的 job 不在发布 DAG 与必检名单） | 无 |

**为什么不需要补 Security Scan 的替代项**：bandit 从未消失——它作为
`Code Quality Check` 的阻塞步骤继续失败即红，且 lint 在 release-gate.needs
（阻塞链）；必检名单需要的是「存在的上下文名」，`Security Scan` 这个名字
已无对应物，留在名单只会让每个 PR 永久挂起等待。

### 管理员一次性动作清单（仓库设置侧，本波不可达）

1. 从必检名单移除 `Security Scan`（12-18/19 波提出，至今未清；本波复核后再次提交）。
2. （可选）加入 `Ruff Quick Check`；不加亦安全（发布链承载）。
3. （可选，上波已提）加入 `Config Gates (Compose + Transport)`。

---

# 12-20/21 波（P2 头部全绿验证目标）读取记录

> 2026-12-21T00:23Z 本波落盘读取（`gh run list --branch master --limit 12` +
> 每条运行一次 `gh run view` 的单次读取；无 --watch、无后台监视）。
> 基线头部 `345d3c4aa`（Merge PR #2484 python-workbench v3，
> 2026-12-20T15:04:52Z 入队）。此前 12-19 波七条（#2479–#2485、#2482）与
> #2478、#2486 已于 2026-12-20 07:24–15:04 UTC 全部合并；更早提交的运行被
> 队首新推送按 R1 语义取代/取消（`gh run list` 显示 completed/cancelled，
> 非测试失败）。

## 本波头部运行清单（三条）

| 工作流 | run id | 提交 | 触发 | 读取时间（UTC） | 结论 |
|---|---|---|---|---|---|
| CI/CD Pipeline | **50641360559** | `345d3c4aa` | push (#2484) | 2026-12-21T00:23Z | **未完成**（入队 9h19m；16 个 job 物化后 14 个 queued、2 个 skipped，`Independent Production Image Build` 与 `Rollback Deployment` skipped——依赖 job 未成功，符合预期） |
| contract | **50641360657** | `345d3c4aa` | push (#2484) | 2026-12-21T00:23Z | **未完成**（contract (3.12)、contract (3.13) 均 queued） |
| CI Queue Triage | **50641360529** | `345d3c4aa` | push (#2484) | 2026-12-21T00:23Z | **未完成**（guarded job queued；read-only report job 非 push 触发面，skipped） |

- **失败步骤与首批错误行：无**——三条运行均未开始执行（排队，0 个 job
  抢到执行器），没有产生任何失败步骤或错误日志行。
- 判读：与 12-17/12-18/12-19 三波同型——账号级执行器仍单并发，头部运行
  入队 9h19m 未开始执行，容量问题未解。本波如实记录「未完成」，后续波次
  继续单次重读；本波 PR 按纪律不合并、不等线上 CI。

### 第 2 次读取（2026-12-21T10:00Z，本波 PR #2488 创建后复读）

单次读取（`gh run list --branch master --limit 12` + 每条运行一次 `gh run view`；
无 --watch、无后台监视）。头部未变，仍为 `345d3c4aa`。

| 工作流 | run id | 事件 | 创建时间（UTC） | 结论（本次读取） |
|---|---|---|---|---|
| CI/CD Pipeline | 50641360559 | push | 2026-12-20T15:04:52Z | **未完成**（status=queued；入队 18h55m，14 个 job 仍 queued、2 个 skipped，0 个 job 开始执行） |
| contract | 50641360657 | push | 2026-12-20T15:04:52Z | **未完成**（contract (3.12)、(3.13) 均 queued） |
| CI Queue Triage | 50641360529 | push | 2026-12-20T15:04:52Z | **未完成**（guarded job queued；read-only report job skipped） |
| CI/CD Pipeline | 50759006106 | schedule | 2026-12-21T08:19:57Z | **未完成**（夜间定时触发的同一 sha 运行；14 个 job queued、2 个 skipped） |
| quality-e2e | 50768970817 | schedule | 2026-12-21T09:21:48Z | **未完成**（夜间定时；4 个 job 全部 queued） |

- **失败步骤与首批错误行：无**——五条运行均未开始执行（job 级 0 个
  in_progress、0 个 failure）。三条 push 运行的 `updatedAt` 停在
  2026-12-20T15:27Z（入队后约 23 分钟），其后无任何状态变化。
- 判读：push 触发的三条头部运行入队近 19 小时仍未抢到执行器，与第 1 次读取
  及前三波同型（账号级单并发执行器容量问题）；同 sha 的两条 schedule 运行
  加入同一队列。补充实测（同次读取）：
  `gh run list --branch master --workflow "CI/CD Pipeline" --status success`
  最近一条为 **2026-11-04T12:04Z**（run 41826057718，`3036a710d`）——按
  GitHub 运行历史，master 的该流水线自 11-04 起没有 success 结论的运行。

---

# 12-22 波（五路合并后结构性阻塞清理）

基线头部 `e46e2a67c`（Merge PR #2499，P1–P5 五路一次落地）。本节记录三项
仓库设置/工作流/主干门禁侧的确定性修复；不改变 release-blocking 的安全语义。

## 1. 必检名单移除已不存在的 `Security Scan` 上下文

- 只读接口实测：`required_status_checks.contexts` 原为
  `["Backend Tests", "Frontend Tests", "Code Quality Check", "Security Scan"]`，
  `strict=true`。
- `Security Scan` 作业自 #2472 起已并入 `lint`（Code Quality Check）的
  `Run Bandit Security Scan` 阻塞步骤；`production.yml` 中不再存在同名 job，
  因此该必检上下文对任何 PR 都永久等待，受保护路径结构性不可达。
- 2026-12-22 经分支保护 API 移除该上下文；移除后实测为
  `["Backend Tests", "Frontend Tests", "Code Quality Check"]`，`strict=true`。
- bandit 仍在 `Code Quality Check` 内以 `-ll -ii` 阻塞，且 `lint` 在
  `release-gate.needs`——安全门禁语义未放宽。

## 2. ADS Source Registry Lint 补齐传递依赖

- 失败实证：P1/P2/P3 的 Code Quality Check 均在
  `ADS Source Registry Lint (DS1 / ADR-0171)` 步骤以
  `ModuleNotFoundError: No module named 'pydantic_settings'` 失败。
- 根因：该步骤的极简安装面只有 pydantic / pyyaml / requests，而
  `check_source_registry → source_registry → app.core.config` 需要
  `pydantic-settings`，能力声明核对 → `data_fabric.security` 还需要
  `httpx`。脚本与 master 代码均未缺依赖声明，缺的是 CI 安装面。
- 修复：按 `requirements.lock` 钉版加入 `pydantic-settings==2.16.4` 与
  `httpx==0.29.0`；新增
  `tests/test_ci_local_gate_contract.py::test_source_registry_lint_installs_transitive_dependencies`
  机械核对安装面与 lock 一致。本地契约测试通过；另建只装该步五个钉版包的
  最小虚拟环境实跑 `check_source_registry.py`，结果 `[lint] OK — no errors`。

## 3. 主干既有失败收敛与锁文件

- 以五路合并后 CI 失败用例并集（27 项）为基线：纯净 `e46e2a67c` 上
  18 failed / 86 passed；本波修复后同集合 **105 passed / 0 failed / 1 skipped**。
- 修复面：通知出站模型显式注册、两个 egress 环境键钉扎、栅格 opener
  测试超时策略解耦、两个工具 capability 声明与平台绑定、StoryMap 域关键词、
  artifact_registry 静态探针 docstring 误报、parity golden、j95 刷新恢复等待。
- `requirements.lock` 仅 `fastapi 0.168.3 → 0.168.4`（补丁版）；验证环境实际
  安装 0.168.4 后复跑失败并集全绿，`refresh_derived_artifacts.py --check`
  全部 fresh。
- 前端全量 `test:ci --maxWorkers=2`：836 文件 / 7803 tests 全过；typecheck、
  lint、build 均退出码 0。完整冒烟 52 通过 / 2 跳过 / 1 个无关 j4 超时，
  j4 隔离重跑通过；j95 在完整冒烟内通过。
