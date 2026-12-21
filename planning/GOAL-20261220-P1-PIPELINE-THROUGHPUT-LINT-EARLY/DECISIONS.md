# DECISIONS — GOAL-20261220-P1 流水线依赖链提速

基线：origin/master `345d3c4aa`（12-20 实测无前移）。全部改动限 production.yml、
ci-queue-triage.yml、tests/test_ci_*（1 处断言宿主适配）、2 个迁移契约测试的
承载 job retarget（先例：12-18 波 WP2 合并时同样适配过这两个文件）、
docs/quality/{MASTER_CI_STATUS,README}.md。

## D0 实证前提（推翻任务书的一个隐含假设，全部后续决策据此校准）

**同层（无 needs）作业不按 YAML 定义顺序调度。** 证据（gh jobs API，2026-12-20 取证）：
- run 50600881215（12-20，当前结构）：排队 7h07m 后 16 个首批 job 的 startedAt
  **全部精确等于同一秒 15:23:49Z**——同刻整批派发，无先后可言；
- run 50377399420（12-18，pre-WP2）：定义 #17 的 deploy-config 第 2 个启动、
  定义 #2 的 compose-config 第 5 个启动、定义 #4 的 gis-manifest 第 3 个早于
  定义 #3 的 lint——启动序由 runner 队列动态决定，与定义顺序、databaseId 均不一致。

**只有 needs 边产生真实先后约束。** 因此本波「前移」类改动的收益机制是：
与安装链解耦、并行容量下的真实并发、减少排队条目与执行器分钟数——不是
「排到队首」。详见 BASELINE.md §3.3。

## D1（WP2）Ruff 独立快门作业：迁出而非双份执行

**决策**：新增 `ruff-quickcheck`（显示名 Ruff Quick Check，jobs 映射首位，零
needs，timeout 10min，步骤 = checkout + setup-python + `pip install ruff==0.16.8`
+ `ruff check --output-format=github app/ tests/ scripts/ main.py manage.py`）；
lint job 内的 Install/Run Ruff 两步**删除**（其余步骤逐字不变）；ruff-quickcheck
加入 release-gate.needs（9→10）。

**取舍**：
- lint 内保留双份执行被否——单执行器上每条 run 白付 ~1.1 分钟执行器时间，
  与提速目标相悖；判定命令逐字迁出（含 TEST-10 的 ruff==0.16.8 pin），
  ci-local.sh 对齐契约由 test_ci_local_gate_contract 钉住（断言宿主改为
  ruff-quickcheck，命令面不变——该文件属本波所有权 tests/test_ci_*）。
- nightly 三 job 的 `needs: [lint]` 不改为 `[ruff-quickcheck, lint]`——nightly
  非吞吐瓶颈，改动面与收益不成比例（如未来需要，一行即可）。
- 收益口径（诚实）：Ruff 结论延迟不再受 lint 安装链（pnpm/Node/frontend
  install/mypy 工具链）牵连——快门作业一旦被派发 ~2min 出结论；并行容量 ≥2
  时与镜像构建同层并发。12-18 run 里 lint 排队 1h48m 的根因是执行器占用，
  本波不（也不能）改变单条 run 内的派发序（D0）。

## D2（WP3a）制图闸门与镜像构建同层：事实确认 + 快门层分组

**决策**：cartography-smoke 定义位置从 test-perf 之后（#10）前移至
docker-build-smoke 之后（快门层：ruff-quickcheck → docker-build-smoke →
cartography-smoke），步骤/services/timeout 逐字不变；无新 needs 边。

**依据**：两者改前改后都是零 needs（同层），GitHub 语义下本就同刻整批派发
（D0）；12-18 run 制图门排队 2h07m 是执行器占用而非依赖等待。本条交付的是
「同层并行」的**事实声明与分组可读性**（依赖图对照见 D6），以及任务书验收
所需的图前对照。任务书「目前排在镜像构建之后」按 DAG 语义不成立（11-06 起
已无镜像依赖边），按单执行器排队观察成立——两种口径都如实记录。

## D3（WP3b）服务复用：迁移门迁入 real-services-smoke（而非反向）

**决策**：DB Migration Gate 的 4 步（Bootstrap fresh PostGIS / Run Alembic
Upgrade Head / Migration Number Allocation Check / Model vs Migration Drift
Check）从 perf-budget-gate 原样迁入 real-services-smoke（置于其冒烟 pytest
之前）；perf-budget-gate 删除 postgis service；release-gate.needs **逐字不变**
（9 项原样保留——这是「needs 语义不变」的最强形式）。

**方向取舍**（反向 = 把冒烟并入 perf-budget-gate 会被否）：
1. test_real_services_ci_wiring.py 钉住 real-services-smoke 的 job 存在、
   postgis+redis 双服务、-m real_services、celery 生产配置、REAL_SERVICES=1、
   release-DAG 成员——反向合并要重写它 ~10 处断言并删 job、改 needs；
   本方向只 retarget test_deploy_migration_wiring ×2 + test_deploy_db_state ×1
   （爆炸半径 3 vs ~10，且两文件在 12-18 波 WP2 合并时有同类适配先例）。
2. release-gate.needs 字面不变（反向需 9→8 并删真实服务冒烟的独立上下文名，
   required-check 视角下上下文名也要多解释一条）。
3. real-services-smoke 的 PG 用例与「迁移先行」兼容（核实过）：
   test_postgres_full_chain_and_postgis 自身 down base→up head（幂等收尾于
   head）；test_storage_differential 的 create_all 是 checkfirst 语义，迁移已
   建表时跳过（drift check 先行保证迁移面=模型面）。
4. **顺序约束**：迁移门必须在冒烟 pytest 之前——bootstrap entrypoint
   （ADOPT_LEGACY_SCHEMA=false）要求全新受管库；冒烟先跑会污染库状态。
   迁移先行的语义与改前完全一致（service 拉起即全新库）。

**收益（确定性）**：每条 run 少拉 1 个 PostGIS 容器 + 少 1 次全量依赖安装
（迁移步骤复用冒烟的安装面），估省 3–5 分钟执行器时间 + 1 个排队条目减少
（perf-budget-gate 实跑从 ~10 分钟降到 ~6–8 分钟）。

## D4（WP4）push 运行并发分组：择方案①（分诊清理扩权），否决②

**约束**：顶层并发 `cancel-in-progress` 只对 pull_request 为真是治理测试锁定
的不变量（tests/test_ci_workflow_governance_contract.py），不动。

**方案①（实施）**：ci-queue-triage.yml 的 push 路径 `--rules R1` → `--rules R1,R3
--r3-events push`。
- R3 = 同工作流同提交同事件的重复活动运行只留最早一条：去重只比较运行间
  字段，**不依赖头部判定 → 无 R2 的头部竞态**（12-18 波禁 R2 上 push 的理由
  对 R3 不成立）；R3 命中含 in_progress 作业的运行仍被在途部署保护守卫保留；
  每轮 master push 后自动生效，与既有 R1 清理同机制。
- **`--r3-events push`（review P1-1 清偿，2026-12-21）**：初版直接 `--rules
  R1,R3` 被独立对抗 review 证伪——R3 的「保留最早、取消最新」只对 push 事件
  无条件正确（最早那条验证同一提交并完成 deploy）；dispatch 运行携带操作员
  输入（两次 dispatch 输入可不同，如补发的回滚确认）、schedule 是新鲜
  nightly，无人值守车道对这两类自动取消会静默丢最新意图，且在途部署保护
  只覆盖已开跑的运行（纯 queued 不设防）。reviewer 以脚本 triage() 模拟
  「2 schedule + 2 dispatch 同 sha」复现较新者被判 stale。修复：
  `scripts/ci_queue_triage.py` 的 triage() 加 `r3_events` 白名单参数（缺省
  None = 全部事件，向后兼容），CLI 加 `--r3-events`（非法事件名退出码 2），
  push 车道传 `--r3-events push`。**所有权说明**：该脚本不在任务书授权清单
  （其测试文件 tests/test_ci_queue_triage.py 在 tests/test_ci_* 内）；本波
  授权过 check_merged_prs_on_master.py「仅接线所需的最小改动」——同一精神
  下，此处是接线 P1 要求的「R3 自动清理」能安全落地所需的最小、向后兼容
  的参数化（3 处调用点 + 1 个参数 + 3 个新单测），特此记录供 wave owner 复核。
- 成本：R3 命中需探测重复集与在途作业（只读 API；常态重复数为 0，近零成本）。

**方案②（否决）**：给 push 运行加「头部等待」提示作业。
- 在饱和的单执行器上新增一个必跑作业，即使 ~30s 也占执行器并推后所有真闸；
- 排队时长已有两个只读读取面（MASTER_CI_STATUS 单次读取协议 + 每日 03:23
  只读分诊摘要），报告器自身还要排队——饥饿场景下其摘要滞后数小时，不可用；
- 只增加可见性、不减任何队列条目，与「不再饿死」目标方向相反。

**诚实局限**：跨提交取代（R2：master push 运行被后续合并的新 push 排后）仍
保守留人工确认——那是 12-18 波显式的竞态决策，本波不改；①+既有 R1 把
「push 事件的队列垃圾」清理闭环，R2 与 dispatch/schedule 重复继续走手动
dispatch（带在途保护）。

## D5（WP6）守卫接入夜间：复用既有 schedule 车道，不新增 cron

**决策**：ci-queue-triage.yml 已有每日 03:23 UTC schedule（12-18 波为只读
分诊报告而设）。本波把合并完整性守卫接入该 schedule 车道：
- `triage-readonly-report`（无 actions:write，结构上只读）新增
  「Merged-PR master-arrival guard (schedule, report-only)」步骤：
  `git fetch origin master` + `check_merged_prs_on_master.py --master-ref
  origin/master --days 7 --summary`；丢失项 → 脚本退出码 1 → 作业失败 +
  摘要清单。窗口显式 7 天（与脚本默认一致，写明是防漂移）。
- push 路径既有守卫步骤的触发面扩为 push + workflow_dispatch（手动只读触发
  也能出守卫报告；脚本本身无任何取消/改写能力，在含写权限的 job 里执行亦只读）。
- 不新增第二个 cron：同一执行器预算下不加新的每日作业。

## D6 release-gate 上游闸门集合等价核对表（静态核对实测输出）

无环 / 无悬空引用 / Kahn 拓扑完整消化：BEFORE 19 jobs、AFTER 20 jobs，均通过
（tests/test_ci_workflow_governance_contract.py OK）。

| 逻辑闸门 | 改前承载 | 改后承载 | release-DAG 成员 | 判定命令 |
|---|---|---|---|---|
| Ruff | lint 步骤 | **ruff-quickcheck（新增）** | lint→（原隐含）；现 ruff-quickcheck 显式 | 逐字不变 |
| mypy/debt/bounds/consistency/import/skills/ADS/ESLint/bandit | lint | lint（不变） | ✓ | 逐字不变 |
| compose/transport（nginx -t / redis entrypoint） | config-gates | config-gates（不变） | ✓ | 逐字不变 |
| Backend 分片+聚合（75% 覆盖率） | test-backend(+gate) | 不变 | ✓ | 逐字不变 |
| Frontend | test-frontend | 不变 | ✓ | 逐字不变 |
| 性能回归 harness | test-perf | 不变 | ✓ | 逐字不变 |
| 制图闭环 | cartography-smoke | 不变（仅定义位置前移） | ✓ | 逐字不变 |
| API 契约 | contract-gate | 不变 | ✓ | 逐字不变 |
| perf 预算（--self-test + 20 迭代） | perf-budget-gate | perf-budget-gate（不变） | ✓ | 逐字不变 |
| **DB 迁移门（bootstrap→alembic→alloc→drift）** | perf-budget-gate | **real-services-smoke** | ✓（needs 成员不变） | 步骤+env 逐字迁移 |
| 真实服务冒烟 | real-services-smoke | real-services-smoke（步骤追加） | ✓ | 逐字不变 |
| GIS manifest（非阻塞） | perf-budget-gate 步骤级 continue-on-error | 不变 | （原本就不在 DAG） | 逐字不变 |
| 依赖审计三步（非阻塞） | lint 步骤级 continue-on-error | 不变 | （原本就不在 DAG） | 逐字不变 |

release-gate.needs 对照：`[lint, config-gates, test-backend-gate, test-frontend,
test-perf, cartography-smoke, real-services-smoke, contract-gate, perf-budget-gate]`
→ `[ruff-quickcheck, lint, config-gates, test-backend-gate, test-frontend,
test-perf, cartography-smoke, real-services-smoke, contract-gate, perf-budget-gate]`。
kept 9 / added 1（ruff-quickcheck）/ removed 0。任何被移动闸门失败 → 承载 job 红
→ release-gate 跳过 → build/deploy 不启动：与改前逐闸等价。

### 依赖图前后对照（分层视图）

```
BEFORE（19 jobs）                          AFTER（20 jobs）
depth0: docker-build-smoke(PR)             depth0: ruff-quickcheck（新，最前）
        config-gates                               docker-build-smoke(PR)
        lint                                       cartography-smoke（前移分组）
        test-backend ×6                            config-gates
        real-services-smoke(postgis+redis)         lint（无 ruff 步骤）
        contract-gate                              test-backend ×6
        perf-budget-gate(postgis)                  real-services-smoke(postgis+redis+迁移门)
        test-perf                                  contract-gate
        cartography-smoke（定义#10）               perf-budget-gate（无 service）
        test-frontend                              test-perf
        rollback                                   test-frontend
depth1: test-backend-gate←test-backend             rollback
        nightly 三 job←lint                depth1: test-backend-gate←test-backend
depth2: release-gate(9)                            nightly 三 job←lint
depth3: build←release-gate                 depth2: release-gate(10，成员 kept9+added1)
depth4: preview(PR)/deploy-prod(push)      depth3: build←release-gate
                                           depth4: preview(PR)/deploy-prod(push)
```

## D7 预计排队/墙钟变化（单执行器口径，诚实量化）

- 每条 run 少 1 个 PostGIS 拉起 + 1 次全量安装：执行器分钟 −3~5；
- lint 少 2 步（ruff 安装+执行）：−1~2 分钟；
- 队列条目：job 定义 19→20（+ruff-quickcheck ~1 分钟条目），但同提交重复
  push 运行被 R3 自动清理——在 12-20 实测「26 条活动运行、23 条过期」的
  队列里，过期条目的清空比单条 run 内部省时高一个量级；
- 闸门反馈：Ruff 与制图门的结论产生时点与各自作业被派发的时点解耦
  （~1–2 分钟 / ~16 分钟作业时长），不再被 lint 安装链或定义序观感拖尾。
- **12-21 续读的保留意见（收益未被度量）**：上列各项是静态推算，本波没有
  一次线上 run 可对照——续读时头部 run 入队 18h56m 仍未被分配 runner，队列
  18 条活动运行无一条命中 R1/R2/R3，且接口显示历史 job 跑在 GitHub 托管
  runner 上、仓库无自托管 runner（详见 MASTER_CI_STATUS「执行器诊断」与 D11）。
  第 3 条引用的「26 条活动、23 条过期」是任务书给出的 12-20 读数，本波没有
  复现到；实际墙钟收益需在 runner 恢复分配后度量。

## D8 文件所有权与越界记录

- 所有权内改动：production.yml、ci-queue-triage.yml、tests/test_ci_local_gate_contract.py、
  docs/quality/MASTER_CI_STATUS.md、docs/quality/README.md（CI 节）。
- 所有权外的**必要**适配（均有 12-18 波同类先例，断言意图逐字保留、仅 retarget
  承载 job）：tests/test_deploy_migration_wiring.py ×2、tests/test_deploy_db_state.py ×1。
- 零触碰：P2–P5 占用面、scripts/ci_queue_triage.py、scripts/ci-local.sh、
  contract.yml、quality-e2e.yml、分支保护设置、后端六分片结构、全部闸门判定命令。

## D9 独立对抗 review 结论与清偿（2026-12-21）

结论 **ACCEPT-AFTER-FIXES**（P0×0 / P1×1 / P2×2 / P3×3）。reviewer 独立跑通
治理不变量（含自写脚本复推）、78+63 passed、ruff@0.16.8 exit 0、编程比对
needs/迁移步骤逐字节等价。

| 项 | 内容 | 清偿 |
|---|---|---|
| P1-1 | push 自动 R3 无事件域限定：同 sha 的 dispatch/schedule 排队运行（含补发的回滚 dispatch、新鲜 nightly）会被「取消最新」静默清掉 | **已修**：`--r3-events push`（triage() 加白名单参数，缺省不变；CLI 非法值退 2）；reviewer 模拟场景修复前 stale=[2,4] → 修复后 []；新增 3 单测（push 重复仍清、dispatch/schedule 豁免、非法值退 2）；三处「无部署风险」表述改为精确的事件域论证（workflow 头注/步注、README） |
| P2-2 | 守卫步会被同 job 前置分诊步的失败连带跳过（步级默认失败即跳后续） | **已修**：两个守卫步 `if: always() && <事件域条件>`（纯只读 + 写摘要，失败安全，每次触发必给到达性结论） |
| P2-3 | 迁移门新承载形态无一次真实 CI 执行（runner 未被分配，仅静态/本地验证） | 如实披露；reviewer 静态核过全部上下文差（漂移 pytest 的 ambient env、冒烟起点=已迁移库、-m real_services 全集自恢复），结论「顺序约束安全，无预期冲突」；**落地条件 = 首个绿色 real-services-smoke CI run**（PR body 残余风险列明） |
| P3-4 | 脚本 docstring/help「push 只跑 R1」过时 | **已顺手修**（脚本参数面本就随 P1-1 触碰） |
| P3-5 | LEDGER 轮 6「8 文件」账面（提交实触 10 文件，含 planning） | **已修**（LEDGER 更正） |
| P3-6 | README「零安装面」措辞偏松；production.yml「与镜像构建同层并发」仅 PR 事件成立 | **已修**（README 改「仅 ruff 一个 pip 安装面」；workflow 注释加事件域限定） |

## D10 所有权登记更新（随 P1-1 清偿）

实际触碰文件在 D8 基础上增加：`scripts/ci_queue_triage.py`（P1-1 最小参数化，
理由与边界见 D4）、`tests/test_ci_queue_triage.py`（所有权内 tests/test_ci_*，
+3 单测）。其余不变；P2–P5 占用面仍零触碰。

## D11 续读与更正（2026-12-21T10:00–10:09Z，PR #2487 创建约 9.5 小时后）

**目的**：验收项「手动只读触发一次并把摘要贴入 PR body」在收尾时只完成了一半——
dispatch run 50698905916 已触发但仍在排队，PR body 贴的是本地等口径输出。
续读确认该 run 仍 queued（9h51m，一步未执行），作业摘要依旧不存在；以下是
续读带出的三项更正与两项新事实。

### 更正 1：「执行器离线」是没有接口证据的推断

本波开局/收尾写的「执行器离线/未取活」只是从「0 条 in_progress」反推。续读的
只读接口读数：仓库级 runner 列表 `total_count=0`；run 50377399420 的历史 job
`runner_group_name="GitHub Actions"`（GitHub 托管 runner）；仓库 public；GitHub
状态页 Actions=operational。准确表述应为：**job 请求 GitHub 托管 `ubuntu-latest`，
约 19 小时未被分配 runner**。既有文档（前序各波）的「账号级自托管执行器并发≈1」
口径与此不符，本波不改写他波小节，只在本波节落盘读数（MASTER_CI_STATUS
「执行器诊断」）。成因在账号/平台侧，仓库接口看不到；账号级限流只是假设。

### 更正 2：三处凭印象填写的时间戳

- 本波开局读数实际在 2026-12-20T23:40Z（`gh run list` 对头部 run 的 elapsed
  8h35m 反推），初版误记为 16:05Z（MASTER_CI_STATUS）与 16:00Z（BASELINE）。
- 必检名单只读接口的首读在开局（≈23:45Z，未单独记时），初版用 sed 批量盖成
  00:02Z；续读 10:05:50Z 复核，结果一致。
- PR_BODY 的本地分诊/守卫摘要时间（00:12Z、占位符 00:0xZ）改为续读的带时间戳
  输出（10:01:51Z / 10:05:55Z）。

### 新事实 1：PR 最新提交的运行 pending 在同分支旧提交运行之后

续读时 18 条活动运行 = 15 queued + 3 pending；3 条 pending 恰是 #2487/#2488/#2489
各自**最新提交**的 Pipeline 运行，卡在同分支**旧提交**运行（queued）之后。PR 并发组
的 cancel-in-progress 只在旧运行进入 in_progress 后触发，runner 不来则新旧都挂起。
这类运行（同分支、旧 SHA、PR 仍开放）R1/R2/R3 均不命中。**本波不扩规则面**
（规则语义变更超出本波对分诊脚本的授权）；留作后续波次的规则候选。本波未手动
取消任何运行——分诊工具的现行策略是保留它们，手工越权取消与该策略不一致。

### 新事实 2：与兄弟 PR #2488（P2）在同一文件同一位置追加

#2488 与本 PR 都在 `docs/quality/MASTER_CI_STATUS.md` 末尾（同一锚点之后）追加
小节（#2488 +26 行；本 PR 追加更长，续读后继续增长）。先合并的不受影响，**后合并的一方 rebase
时会有纯文档的文本冲突**，解法是两节都保留（按波次先后排列）。#2489（P3）与本波
16 个文件无重叠。
