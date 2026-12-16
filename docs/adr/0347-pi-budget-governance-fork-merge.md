# ADR-0347：Pi 上下文预算治理（装入保留带 + 说明长度护栏 + 预算报告）与分叉族合并、上游哨兵复跑

**Date:** 2026-12-16（基线 2026-12-15）
**Status:** 已实现
**Branch:** `zcode/p5-pi-budget-governance-fork-merge-20261215-314a441f`
**Baselines:** ADR-0344（分叉族 v2）· ADR-0342（分叉产品化/自适应 tier2）· ADR-0339（瘦身/可观测面板）· origin/master `314a441fa` · vendor pin v1.8.0（gitlink `867444aa6`，不变）· floor v1.5.1（不变）

## Context

#2446 的 PR_BODY 如实披露了两条结构性事实：

1. **两道 schema 预算贴边**（既有设计）：tier-2 18KB 余量 11 字符（基线
   18）、动态面 32KB 余量 24 字符（基线 25）。预算按序贪心装入，任何
   工具说明变长都可能挤掉后面的工具，**变短也会放进新的**（贪心回填）
   —— 临界状态无法通过压缩说明本身解除；每轮上下文架构漂移都要人工
   重锚。且 `test_context_schema_bytes_gate[multi_domain_turn]` 在基线
   就是红的（39940 > 39467，+473 = #2446 自己为检索加长的 tier-1 说明，
   其 PR_BODY 明认「在基线就是红的，本 PR 没有改结构基线」）。
2. **分叉族没有合并能力**：ADR-0342 落地分叉、ADR-0344 落地族树与逐
   turn 检查点，12-13 波把「跨分叉族的会话合并」列为未入选候选 ——
   分叉出去的决策、用量与产物没有回到主会话的通道，族成员越分越散。

本波在 `314a441fa` 实测（单一测量源 `pi_surface_budget_report`）：
tier-2 network 余量 158 / multi 142、动态面 network 18 / no_domain 75 /
multi 121 —— 贴边确证。

## Decision

1. **装入保留带（WP2 核心）**：两道预算各显式预留 1KB 装入禁区 ——
   tier-2 贪心在 `_tier2_schema_budget_bytes(n) − reserve` 收口
   （`TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB`，默认 1）、动态面在
   `budget − reserve` 收口（`PI_SURFACE_HEADROOM_RESERVE_KB`，默认 1）；
   两开关 `=0` 精确回滚既有行为。装入结果**按构造**满足
   `预算 − 实际占用 ≥ 1KB`：单件说明变长 ≤1KB 不再挤掉任何已装入工具，
   说明漂移在保留带内被吸收，「把临界余量变成可维护预算」。代价如实
   披露：密集面尾部 1-2 件 tier-2 不进首轮投影（list_available_tools
   自救与 tool_search 发现不变）；多域饱和轮 count 门保持 55 不涨
   （multi packed 22→22，被吸收的恰是会触发回填的空隙）。ADR-0339 WP4
   的「预算下调落到 face」为同方向先例；本波不删任何注册工具。

2. **说明长度护栏 + 压缩（WP2）**：tier-1 ≤ 512 字符、tier-2 ≤ 640
   字符（依据写在测量模块 docstring 与测试里）。护栏测试
   `tests/quality/test_tool_description_guardrail.py`（超限 fail 信息给
   「截断到多少 + canonical 面当前被挤出谁」）+ 脚本
   `scripts/pi_tool_description_budget.py --check|--report [--json]`。
   测量单一来源 `app/services/chat/pi_surface_budget_report.py`
   （tier-2 spy 观察真实贪心、动态面 spy 观察 `apply_surface_byte_
   budget`，不复制贪心逻辑）。历史违例三件压缩（不改语义；字段描述与
   summary 已承载细节）：`webgis_component_update` 1307→615、
   `spawn_subagent` 1009→压缩（role 预算清单移入 role 参数描述，模型
   仍可见）、`vector_change_proposal_create` 804→压缩（中英去重，检索
   词句保留）。structural gate 三 case 字节随保留带回落**全绿且基线
   文件零改动**（multi 39940→39336 ≤ 39467；count 55 不变 ≤ 52+3）。

3. **预算报告 + 装入顺序稳定性（WP3/WP4）**：pi_doctor surface 域新增
   budget facts（上限/占用/余量/保留带/被挤出名单，`--json` 可被前端
   直读）；pi-observability 端点加性 `tool_budget` 块 + 前端
   PiObservabilityPanel 预算区（原生 SVG 双条 + 挤出名单，键盘可达，
   chat.json 两语种只新增键）。装入顺序写明并测试：tier-2 rank
   `(-显式标识符命中, min(域排名), front_door, name)`、V3 `(-score,
   name)` 均为全序（name 兜底）；双目录实例 + 同实例复跑逐位一致
   （`test_pi_headroom_reserve.py`）。

4. **分叉族合并（WP5/WP6）**：`POST /chat/sessions/{id}/fork-merge
   {source_session_ids}`（1..8，条目级非空 + 保序去重；auth-enforcing
   双守卫；**两阶段** —— 全部来源校验先于任何 mutation/记账）。三面
   合并与冲突策略见 PI_RUNTIME_CONTRACT §23.4：决策日志按 ts 升序跨
   来源归并追加 + `tool_args.fork_merge` 来源标注 + 幂等双保险
   （一级 per-source「内容+扫描序位置」指纹 `session-fork:merge-index`
   alias；二级 target 日志现场键兜底裁界/读失败）；
   产物以来源登记为准（status/replaces/created_at/inputs 全保留，血缘
   边随落地重建，同 id 跳过）；用量行复制 turn_id 改写为确定性派生 id
   `mg-<sha256(target|turn)[:16]>`（**掺 target** —— 全局唯一列下跨
   target 二次合并不再撞键；`mg-` 前缀行不随链式合并再传播，同一事实
   不逐级翻倍），DB 唯一键兜底幂等；族判定 = **真族根**（meta 链上行，
   fork-tree 同口径，depth ≥2 可合并回族根）；**检查点不合并**（契约
   禁止静默继承），对来源检查点给只读 revalidate 披露 +
   `checkpoint_merged=false` 显式在场；合并事件
   `recovery_action=session_merged` 入 target 决策日志。typed 拒绝：
   来源不存在/非本人 → 404（verify_session_owner 存在性不泄漏）；非
   同族/来源非分叉/自身/全空白 → `fork_family_mismatch` 422。前端 fork-tree-panel 在「当前会话 = 族根」时分叉节点
   呈现合并动作 + 结果摘要（幂等/检查点披露如实），方向语义不发明
   （非族根视角无按钮）。

5. **哨兵复跑（WP7）**：`--from v1.8.0 --to main`（main =
   `43445a305`，v1.10.0-1586，无正式 release tag）：协议四文档逐字节零
   diff、modes/rpc 零变更；隔离构建 PASS、doctor 全 PASS（隔离 vendor
   WARN 预期口径）、契约 23 passed。**不升 pin、不改 floor**；v1.9.0
   触发的 §3 六步义务已于 SENTINEL §7/§8/§10 清偿，本波复跑确认无新
   正式 release → 无新升级对象。报告 = SENTINEL §11 + planning 原文。

## Consequences

- 保留带是预算的常设治理面：后续说明/参数漂移 ≤1KB/件不再需要重锚
  structural 基线；两开关可精确回滚。
- structural 基线文件（`structural_baselines.json`）零改动 —— 多域字节
  门从「基线即红」回到绿，且留有 ~130 字符真实余量。
- fork-merge 为 additive 端点：新 alias（`session-fork:merge-index`）、
  新决策词表（`session_merged`）、新派生 id 空间（`mg-` 前缀）均有界且
  与既有词表/命名空间不碰撞；OpenAPI 快照按派生文件流程刷新（零
  BREAKING）。
- 上游 pin/floor 不变；哨兵报告进入 SENTINEL §11。

## Verification（要点，全量见 PR_BODY）

`pytest tests/quality/test_structural_perf_gates.py`（7 passed，基线未
上调）· `tests/unit/test_pi_headroom_reserve.py`（6 passed）·
`tests/quality/test_tool_description_guardrail.py`（2 passed）·
`tests/unit/test_session_fork_merge.py`（16 passed）·
`tests/test_api_auth_required.py`（42 passed，PUBLIC_MUTATING_ALLOWLIST
零新增）· `scripts/pi_tool_description_budget.py --check`（OK）·
doctor surface 域 budget facts（tier2 headroom 1494 / surface 1273）。

## Independent Review（独立对抗 review，FIX-FIRST → 清偿后复审）

P0×1 / P1×3 / P2×6 / P3×10。逐条清偿（复审 = 关键路径测试复跑全绿）：

- **P0-1** requirements.lock 工作树删除 → 已 `git checkout` 还原（终态
  diff 零改动，依赖文件属 P1 波次所有）。
- **P1-2** 指纹记账先于全部校验 → 中途 404 回滚后重试静默丢决策（已
  实验复现）→ 改**两阶段**：全部校验前置，回归测试
  `test_merge_validation_failure_does_not_lose_decisions`。
- **P1-3** 同来源合并进第二个族会话 IntegrityError 500（已复现）→
  派生 id 掺 target，回归测试 `test_merge_same_source_into_second_`
  `family_session`。
- **P1-4** 护栏 CLI 命中 `/scripts/*` gitignore 不入库 → 白名单负条目
  （`!/scripts/pi_tool_description_budget.py`，g05 先例同款）。
- **P2-5** 观测端点类级 monkeypatch 并发面 → 模块级测量锁（忙时 typed
  `measurement_busy`）+ 端点 `asyncio.to_thread`。
- **P2-6** depth≥2 分叉合并按钮恒 422 → 族判定改真族根（`_family_root_
  deep` 链上行，fork-compare 单跳口径不变），回归测试
  `test_merge_depth2_fork_into_root_ok`。
- **P2-7** 链式合并同一事实逐级翻倍 → `mg-` 前缀行不作为来源事实再传
  播，回归测试 `test_merge_chain_does_not_repropagate_merged_rows`。
- **P2-8** merge-index 裁界/读失败丢指纹 → 重复合并重复追加 → 二级判
  重键（target 日志现场重建，cap 2048）。
- **P2-9** artifact_registry 签名行挤行事故 → 恢复两行。
- **P2-10** merge-index 读-改-写无锁 → `mutation_session_lock(target)`
  与 artifact 账本同锁。
- **P3**：P3-11 保留带 docstring 加前置条件措辞；P3-13 canonical 查询
  三处单一来源断言（`test_canonical_query_single_source_no_drift`）；
  P3-14 guardrail docstring 撤销未实现的 `at_risk_downstream` 承诺；
  P3-15 本地 `_rank` 副本测试改为生产行为断言（rank 排序由既有
  audit4 测试钉）+ 恒真断言修复；P3-16 identity 测试 env 钉住；
  P3-19 全空白来源 typed 422（schema 条目级约束 + 服务层兜底）。
  P3-12（桥直接赋值 vs set_tool_registry）/ P3-17（探测面计入生产
  metrics/receipt，session id 隔离）/ P3-18（决策日志线性扫描 /
  artifacts 失败无分型）/ P3-20（参数描述为护栏未覆盖旁路）如实记录
  未改：改动面与收益不匹配或属既有面既有约束，归后续波次。
