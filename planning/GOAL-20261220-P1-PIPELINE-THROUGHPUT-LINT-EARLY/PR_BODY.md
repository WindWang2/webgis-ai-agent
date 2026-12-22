# PR: p1(GOAL-20261220-P1): 流水线依赖链提速（lint 前移 + 制图闸门并行 + 服务复用 + push 运行并发分组）+ 必检名单变更清单 + 合并完整性守卫接入夜间

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（2026-12-20 夜，P1 基础完善/CI 吞吐方向）；实施 `planning/GOAL-20261219-P3-PIPELINE-GATE-FAILURES-ZERO/DECISIONS.md` D4 的建议 1–3（Ruff 提前反馈、制图闸门与镜像构建同层、迁移门与真实服务冒烟复用服务；建议 4「六分片不合并」遵守）。
- Baseline：`origin/master @ 345d3c4aabd17eed823218cb354dd3df40ef1244`（2026-12-20 23:04 +0800 合入 #2484；执行时实测无前移，rebase 后提交即落在其上）。
- Dedup：open PR/issue 均 0；12-18 P1（#2472 八闸合并）、12-19 P3（D4 画像）为本波的直接前置，增量演进不重复（详见 `planning/.../DEDUP_MATRIX.md`）。

## 根因与证据（Problem Evidence）

1. master 的完整流水线自 12-13 起没有一次跑完：头部 run 50641360559（`345d3c4aa`，push）本波两次读取均 queued（入队 8h57m+，16 job 物化、14 queued）——`.github/workflows/production.yml` 的闸门本身全绿历史（12-18 同提交 contract run success），堵在队列。
2. **服务容器重复拉起是确定性浪费**：`production.yml` 改前每条 run 拉起 **2 个 PostGIS 容器**（`real-services-smoke` 与 `perf-budget-gate` 各一），DB 迁移门 4 步随 perf-budget-gate 的安装面重复一次全量依赖安装（D4 画像：迁移门 3.2min + 冒烟 6.9min 各自等 4h+ 才启动）。
3. **Ruff 反馈被安装链拖尾**：Ruff（~1.1min）是 `lint` 作业内的步骤，前面垫着 pnpm/Node/frontend install/mypy 工具链；12-18 run 里 lint 排队 1h48m 才启动、其内部还要先跑完安装步骤。
4. **实证修正任务书的一个隐含假设**（BASELINE §3.3 / DECISIONS D0）：同层（无 needs）作业是**同刻整批派发**的（run 50600881215 放行后 16 个首批 job 的 startedAt 为同一秒 15:23:49Z），单执行器上的启动先后由 runner 队列动态决定——YAML 定义顺序不是调度优先级；本波所有「前移」的收益口径据此校准（解耦安装链 + 并行容量下真实并发 + 减少队列条目/执行器分钟），如实记录。

## 改动清单（Architecture & Files）

### 依赖图前后对照（快照，详见 DECISIONS D6）

```
BEFORE（19 jobs）                                AFTER（20 jobs）
depth0: docker-build-smoke(PR)                  depth0: ruff-quickcheck（新，jobs 首位）
        config-gates / lint(含Ruff)                     docker-build-smoke(PR)
        test-backend ×6                                 cartography-smoke（前移分组）
        real-services-smoke(postgis+redis)              config-gates / lint(无Ruff)
        contract-gate                                   test-backend ×6
        perf-budget-gate(postgis+迁移门)                real-services-smoke(postgis+redis+迁移门)
        test-perf / cartography-smoke(定义#10)          contract-gate
        test-frontend                                   perf-budget-gate(无service)
        rollback                                        test-perf / test-frontend / rollback
depth1: test-backend-gate; nightly×3←lint       depth1: 同前
depth2: release-gate(9)                         depth2: release-gate(10 = kept 9 + ruff-quickcheck)
depth3/4: build → preview(PR)/deploy-prod       depth3/4: 同前
```

### 逐条设计要点

- **WP2 lint 前移**：新增 `ruff-quickcheck`（显示名 Ruff Quick Check，jobs 映射首位、零 needs、timeout-minutes 10；步骤 = checkout + setup-python + `pip install ruff==0.16.8` + `ruff check --output-format=github app/ tests/ scripts/ main.py manage.py`——与原 lint 步骤逐字一致）；lint 内 Install/Run Ruff 两步删除（其余检查逐字不变）；ruff-quickcheck 加入 `release-gate.needs`（9→10，kept 9 / removed 0——Ruff 红即发布链红的阻塞语义不变）。不再双份执行：单执行器上省 ~1.1 分钟/条 run。作业摘要（验收取证，jobs 映射首位 + 零镜像依赖）：

  ```yaml
  jobs:
    ruff-quickcheck:          # ← jobs 映射第一个 key（其后才是 docker-build-smoke 等 19 个）
      name: Ruff Quick Check
      runs-on: ubuntu-latest
      timeout-minutes: 10
      steps:
        - name: Checkout Code            # actions/checkout@3d3c42e5
        - name: Set up Python            # setup-python@6d4fd22b, 3.12, cache: pip
        - name: Install Ruff Linter      # pip install ruff==0.16.8
        - name: Run Ruff Check           # ruff check --output-format=github app/ tests/ scripts/ main.py manage.py
  # needs: 未声明（零依赖）→ 不依赖镜像构建、不依赖任何 job
  # release-gate.needs: [ruff-quickcheck, lint, config-gates, test-backend-gate,
  #   test-frontend, test-perf, cartography-smoke, real-services-smoke,
  #   contract-gate, perf-budget-gate]
  ```
- **WP3 制图闸门同层**：cartography-smoke 定义位置前移至 docker-build-smoke 之后（快门层分组）；步骤/services/timeout 逐字不变；无新 needs 边（两者本就同层，D0 实证同刻派发——分组是事实声明与可读性，不是调度优先级）。
- **WP3 服务复用**：DB 迁移门 4 步（Bootstrap fresh PostGIS → alembic upgrade head → alloc check → drift check）从 perf-budget-gate **逐字迁入** real-services-smoke（置于冒烟 pytest 之前：bootstrap 要求全新受管库 `ADOPT_LEGACY_SCHEMA=false`；冒烟的 `test_postgres_full_chain_and_postgis` 自身 down base→up head、`test_storage_differential` create_all 为 checkfirst 语义，均与迁移先行兼容）；perf-budget-gate 删除 postgis service。**release-gate.needs 逐字不变**（迁移门仍 blocking：real-services-smoke 在 needs，迁移失败即发布链红）。每条 run 少 1 个 PostGIS 拉起 + 1 次全量安装（估 −3~5 分钟执行器时间）。
- **WP4 push 并发分组（方案①）**：ci-queue-triage.yml push 路径 `--rules R1` → `--rules R1,R3 --r3-events push`——同工作流同提交同事件的**push 事件**重复运行自动清理（保留最早；R3 只比较运行间字段，**无 R2 的头部竞态**；命中含进行中作业的运行仍被在途部署保护守卫保留）。`--r3-events push` 事件域限定来自独立 review 的 P1 清偿：dispatch 运行携带操作员输入（两次 dispatch 输入可不同，如补发的回滚确认）、schedule 是新鲜 nightly——无人值守自动「取消最新」会静默丢最新意图，且在途部署保护只覆盖已开跑的运行（纯 queued 不设防）；实现为 `scripts/ci_queue_triage.py` 的向后兼容参数（缺省 = 全部事件，行为不变）+ 3 个新单测。方案②（「头部等待」提示作业）否决：在饱和单执行器上新增必跑作业占道、可见性已有两个只读面（MASTER_CI_STATUS 协议 + 每日只读分诊摘要）、且不减任何队列条目（DECISIONS D4）。跨提交取代（R2）维持 12-18 波的人工确认口径，未动；治理不变量（cancel-in-progress 只对 pull_request）未动。
- **WP5 必检名单变更清单**（只读核对，未改仓库设置）见下节。
- **WP6 守卫接入夜间**：复用既有每日 03:23 UTC schedule 车道（不新增 cron/作业）：`triage-readonly-report`（无 actions:write，结构上只读）新增守卫步骤 `check_merged_prs_on_master.py --master-ref origin/master --days 7 --summary`——发现「已合并但 head 不在主干上」的 PR 即作业失败并在摘要列出；两个守卫步均 `if: always()`（review P2-2 清偿：不因同 job 前置分诊步的失败被连带跳过——纯只读，失败安全）；push 路径守卫步骤触发面扩到 workflow_dispatch（手动只读触发同样出守卫报告）。
- **测试适配**（5 个文件，断言意图逐字保留）：`tests/test_ci_local_gate_contract.py`（ruff 对齐断言宿主 lint→ruff-quickcheck，所有权内）；`tests/test_deploy_migration_wiring.py` ×2 + `tests/test_deploy_db_state.py` ×1（承载 job retarget perf-budget-gate→real-services-smoke；12-18 波 WP2 合并时有同类适配先例）；`tests/test_ci_queue_triage.py` +3 单测（r3_events 事件域过滤：push 重复仍清 / dispatch·schedule 豁免 / CLI 非法值退 2）。
- 新增：`scripts/ci_queue_triage.py` 的 `--r3-events` 参数（向后兼容，review P1-1 清偿；理由与所有权说明见 DECISIONS D4/D10）
- 新增：planning/GOAL-20261220-P1-PIPELINE-THROUGHPUT-LINT-EARLY/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md
- 修改：`.github/workflows/production.yml`、`.github/workflows/ci-queue-triage.yml`、`scripts/ci_queue_triage.py`、`tests/test_ci_local_gate_contract.py`、`tests/test_ci_queue_triage.py`、`tests/test_deploy_migration_wiring.py`（2 处 retarget）、`tests/test_deploy_db_state.py`（1 处 retarget）、`docs/quality/MASTER_CI_STATUS.md`（新节）、`docs/quality/README.md`（CI 节）

### 必检名单变更清单（WP5，给仓库管理员；只读实测，不修改仓库设置）

`gh api repos/WindWang2/webgis-ai-agent/branches/master/protection/required_status_checks`
（只读实测两次，结果一致：开局 ≈2026-12-20T23:45Z；续读 2026-12-21T10:05:50Z）
→ `{"strict": true, "contexts": ["Backend Tests", "Frontend Tests", "Code Quality Check", "Security Scan"]}`

| 必检名 | 对照结论 | 建议动作 |
|---|---|---|
| Backend Tests | 仍匹配（聚合 job `Backend Tests`） | 无需动 |
| Frontend Tests | 仍匹配（`Frontend Tests`） | 无需动 |
| Code Quality Check | 仍匹配（`lint`；本波 Ruff 迁出后显示名不变，mypy/ESLint/bandit/完整性门仍在） | 无需动 |
| **Security Scan** | **无对应上下文**（bandit 自 #2472 起是 Code Quality Check 的阻塞步骤，在 release-gate.needs 阻塞链上；该项必检自作业合并后对每个 PR 永久等待，近期合并靠管理员权限绕过） | **移除**——为什么不需要补：bandit 判定语义未丢，丢的只是重复的名字 |
| （可选）Ruff Quick Check | 本波新增上下文；在 release-gate.needs 阻塞链上，不加名单亦安全 | 可选加入 |

本波移动面对显示名的影响：**零变化**——cartography/perf-budget/real-services 的 job 键与显示名都不变（只动定义位置与步骤归属）；ci-queue-triage 的 job 不在发布 DAG 与必检名单。

### 守卫只读触发摘要（WP6 验收）

- 手动只读触发：**run [50698905916](https://github.com/WindWang2/webgis-ai-agent/actions/runs/50698905916)**（workflow_dispatch @ 本分支 `610d2655c`，2026-12-21T00:09:03Z，未输 APPLY = 只读；`CI Queue Triage (read-only report)` job 正确 skipped——schedule 专属，`CI Queue Triage (guarded)` 承载只读分诊 + 守卫）。
- **该 run 至今未被分配 runner**（续读 2026-12-21T10:00Z：queued 9h51m，一步未执行）——**它的作业摘要尚不存在**。下面贴的是本地用同一命令跑出的等口径输出；run 一旦执行，其 `--summary` 内容应与此同构。
- 本地等口径只读复核（与 dispatch 只读路径同一命令 `ci_queue_triage.py --rules R1,R2,R3`，2026-12-21T10:01:51Z；开局 00:10Z 首跑时活动运行 4 条，同为 0 过期）：

```
== CI 队列分诊：只读（加 --apply 才会取消） ==
仓库 WindWang2/webgis-ai-agent ｜ 默认分支 master ｜ origin/master 头部 345d3c4aabd1…
活动运行（queued/pending/waiting/in_progress）共 18 条：
  头部三条 push 运行 3 + 本 dispatch 1 + 开放 PR #2487/#2488/#2489 的运行 12 + schedule 运行 2，全部 [保留]
建议清单为空：队列中没有过期运行（当前头部运行全部保留）。
```

- 合并完整性守卫本地实测（与 schedule 步骤逐字同命令 `--master-ref origin/master --days 7`，2026-12-21T10:05:55Z；开局首跑 49 条/0 丢失/exit 0）：

```
已合并 PR 到达主干守卫：最近 7 天 merged 46 条，丢失 0 条
  46 条全部 ✅ 到达主干（❌/🟡/⚠️ 0 条；开局首跑的逐条输出里 #2470 判「到达」，base=feat/qa-open-api-scenes）
exit code: 0
```

### 续读（2026-12-21T10:00–10:09Z，PR 创建约 9.5 小时后，全部单次只读读取）

- master 未前移（仍 `345d3c4aa`）；头部 Pipeline run 50641360559 入队 18h56m 仍 queued（16 job：14 queued + 2 skipped），全账号 0 条 in_progress。
- **更正「执行器离线」**：本 body 初版说「自托管执行器离线/未取活」，那是从「0 条 in_progress」推出的，没有接口证据。只读接口读数：仓库级 runner 列表为空（`gh api repos/{owner}/{repo}/actions/runners` → `total_count=0`）；历史 job 跑在 **GitHub 托管 runner** 上（run 50377399420：`runner_group_name="GitHub Actions"`）；仓库 public；GitHub 状态页 Actions = operational。准确表述：**job 请求 GitHub 托管 `ubuntu-latest`，约 19 小时未被分配 runner**。成因在账号/平台侧，仓库接口看不到（账号级限流只是假设，无法从 API 证实）；workflow 文件的改动减少的是 runner 分钟与排队条目，解决不了「不分配 runner」。
- **PR 最新提交的运行在等旧提交的运行**：#2487 的 `fda196f2c` Pipeline 运行 50701204321 处于 pending，排在同分支旧提交 `6b0e938b2` 的运行之后（PR 并发组的 cancel-in-progress 只在旧运行 in_progress 后触发）；#2488/#2489 同型。这类「同分支、旧 SHA、PR 仍开放」的运行 R1/R2/R3 都不命中。本波未手动取消任何运行（分诊工具现行策略是保留），留作后续波次的规则候选。
- **收益未被度量**：D7 的墙钟/排队收益都是静态推算，没有一次线上 run 可对照；实际效果需在 runner 恢复分配后度量。
- **合并顺序提示**：#2488（P2）与本 PR 都在 `docs/quality/MASTER_CI_STATUS.md` 末尾同一锚点后追加小节——后合并的一方 rebase 时会有纯文档文本冲突，两节都保留即可。#2489（P3）与本波文件零重叠。
- 三处凭印象填写的时间戳已更正（本波开局读数实际在 2026-12-20T23:40Z，初版误记为 16:05Z/16:00Z；详见 DECISIONS D11）。

## 验证命令与输出摘要（Test Evidence）

| 命令 | 结果 |
|---|---|
| `pytest tests/test_ci_workflow_governance_contract.py tests/test_ci_release_gate_contract.py -q` | **15 passed ×4 遍**（145.50s / 143.01s / 138.15s / 105.20s，四遍一致；第 4 遍在续读更正后的最终工作树上） |
| `uvx ruff@0.16.8 check app/ tests/ scripts/ main.py manage.py`（CI 钉版口径，含 review 清偿后的脚本/测试） | **All checks passed! 退出码 0**（本地 .venv ruff 0.17.6 同样通过；续读更正后复跑一致） |
| `python tests/test_ci_workflow_governance_contract.py`（__main__ 快口径） | `OK: 全部 workflow 满足治理不变量`（BEFORE/AFTER 依赖图静态核对：19→20 jobs、无环、无悬空引用，见 DECISIONS D6） |
| `pytest tests/test_deploy_migration_wiring.py::test_ci_has_db_migration_gate_against_postgis tests/test_deploy_migration_wiring.py::test_ci_db_migration_gate_is_release_blocking tests/test_deploy_db_state.py::test_real_postgis_ci_uses_entrypoint_before_alembic_upgrade tests/test_real_services_ci_wiring.py -q` | **13 passed**（迁移接线 2 + db_state 1 + real-services 接线 10） |
| `pytest tests/test_ci_local_gate_contract.py tests/test_ci_backend_coverage_aggregation.py -q`（与治理/发布门同批） | **58 passed** |
| `pytest tests/test_ci_queue_triage.py tests/test_check_merged_prs_on_master.py -q` | **49 + 17 passed**（49 = 46 + review P1-1 清偿的 3 个新单测） |
| 18 个引用 production.yml 的测试文件定向回归（12-18 波同口径） | **216 passed**（108.18s） |
| P1-1 修复复现（reviewer 同场景：2 schedule + 2 dispatch 同 sha） | 修复前 stale=[2,4] → 修复后 stale=[]；push 重复去重由单测钉住 |
| `git diff --check origin/master...HEAD` | 退出码 0（无空白错误） |
| `git diff --name-only origin/master...HEAD` | 16 文件（9 个仓库文件 + 7 份 planning 文档），P2–P5 占用面零命中（见 DEDUP_MATRIX；续核兄弟 PR #2488/#2489 后不变） |
| YAML 可解析 | production.yml（20 jobs）与 ci-queue-triage.yml（guard 步骤 if 面正确）均 `yaml.safe_load` 通过 |

- 纪律：本地串行；构建节流（未构建前端、未跑后端全量；单命令 timeout ≤10 分钟）；不等线上 CI（头部运行与 dispatch run 的结论留待后续波次按 MASTER_CI_STATUS 协议单次读取）。
- 关键 Oracle 多遍一致：验收契约测试 15 passed ×4；ruff 0.16.8 与 0.17.6 双版本通过。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（general-purpose，只读，与实现者独立；自行搭建临时 venv 实跑验证）；结论：**ACCEPT-AFTER-FIXES**，清偿后 P0/P1/P2 全部处理
- 计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×3
- 逐条清偿：
  - `P1-1 push 自动 R3 无事件域限定（同 sha 的 dispatch/schedule 排队运行会被「取消最新」误清，含补发的回滚 dispatch；reviewer 以 triage() 模拟实证）` → `scripts/ci_queue_triage.py` 加向后兼容的 `r3_events` 白名单参数 + CLI `--r3-events`（非法值退 2），push 车道传 `--r3-events push`；reviewer 同场景修复前 stale=[2,4] → 修复后 stale=[]；3 个新单测 + 三处「无部署风险」表述改为精确事件域论证
  - `P2-2 守卫步会被同 job 前置分诊步失败连带跳过` → 两个守卫步 `if: always()`（纯只读 + 写摘要，失败安全）
  - `P2-3 迁移门新承载形态无真实 CI 执行（runner 未被分配）` → 如实披露为残余风险 + 落地条件「首个绿色 real-services-smoke CI run」；reviewer 静态核对全部上下文差结论「顺序约束安全，无预期冲突」
  - `P3-4/5/6（docstring 过时示例、LEDGER 文件数账面、两处措辞）` → 全部顺手清偿
- 未清偿项：无（P2-3 以「落地确认条件」形式跟踪，非缺陷）
- 完整记录：`planning/GOAL-20261220-P1-PIPELINE-THROUGHPUT-LINT-EARLY/REVIEW.md`、`DECISIONS.md` D9/D10

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB/flag 变化；全部闸门判定命令逐字未变，仅承载位置移动；release-gate.needs 保留原 9 项 + 新增 1 项（任何被移动闸门失败仍让发布链失败）。
- 回滚开关：单 commit（`git revert` 即全量回滚到 `345d3c4aa` 行为）；无 env 开关（无状态变更类改动）。
- 残余风险（如实披露）：
  1. 迁移门与冒烟合流后，迁移链失败会让「Real Services Smoke」作业红（显示名不再单独表达迁移门）——判定语义不变，归因看失败步骤名（DRIFT/bootstrap 步骤名与改前一致）；**落地确认条件：合并后首个绿色的 real-services-smoke CI run**（review P2-3：runner 未被分配，本波仅有静态核对 + 本地验证，reviewer 结论「顺序约束安全，无预期冲突」）；
  2. **本 PR 的全部改动都没有一次线上执行**：runner 约 19 小时未分配（头部 run 入队 18h56m、全账号 0 条 in_progress；接口显示 job 请求 GitHub 托管 `ubuntu-latest`、仓库无自托管 runner）。成因在账号/平台侧，workflow 文件不可达，需账号所有者查看 Actions 用量/限制或联系 GitHub 支持；在此之前「墙钟收益」与「迁移门新形态可跑通」都只是静态/本地结论；
  3. R3 上 push（`--r3-events push` 限定）后，同提交的 push 事件重复运行会被自动取消——被取消的是重复者（保留最早），最早那条验证同一提交并完成 deploy；dispatch/schedule 的同提交重复不受自动车道影响（手动 APPLY 车道处置）；若未来出现「故意保留多条同提交 push 运行」的场景需回开（revert 即可）。

## Out of Scope

- 跨提交取代（R2）的自动清理：12-18 波的竞态保守决策不变，仍走手动 dispatch（DECISIONS D4）。
- 后端六分片合并、分支保护设置修改、contract.yml/quality-e2e.yml 结构、闸门判定命令：全部不动（任务书边界）。
- `scripts/ci_queue_triage.py` 的规则语义：本波只加了向后兼容的 `--r3-events` 事件域白名单（review P1-1 清偿）并顺手更新了过时的 docstring/help；**不新增规则**。「同分支、旧 SHA、PR 仍开放」的被取代运行（续读时占队列 18 条中的 3 条）R1/R2/R3 均不命中，是后续波次的规则候选。
- runner 分配停滞（账号/平台侧）：非 workflow 文件可达，见残余风险第 2 条。
- 分支保护必检名单的修改：本波只出清单，不动仓库设置。
