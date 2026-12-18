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
