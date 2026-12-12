# ADR-0342：Pi 会话分叉产品化（fork/fork-compare）、provider 切换事件归属、决策摘要去截断、tier2 饱和轮自适应、线上精度采样管道就绪、哨兵复跑

**Date:** 2026-12-13（基线 2026-12-12）
**Status:** 已实现
**Branch:** `zcode/p5-pi-session-fork-attribution-adaptive-tier2-20261212-55aff956`
**Baselines:** ADR-0339（可观测/披露/瘦身）· ADR-0337（恢复入口/会话包/精度）· ADR-0335（恢复接缝）· ADR-0326/0329（用量台账）· ADR-0318（决策日志）· origin/master `55aff956c` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

12-10 P5 收尾时的残余清单（PR_BODY:66）与本波目标：

1. **provider_switched 归属缺口**：事件 session 绑定依赖 runtime context；
   归属链只有一条通道 —— runtime context 缺席（无 HTTP 绑定的直调路径）
   时事件 session_id 为空串，且无无法归属的计数面（审计确认：HTTP 全
   路径已绑定；稳定空串源是 failback 的设计性不归属 + 无绑定直调）；
2. **决策摘要 >4096 条截断**：`decision_log_summary` 在
   `page_size × max_pages = 4096` 处截断（`truncated=true` 披露）——
   导出包摘要 ≠ 决策日志事实；
3. **分叉无产品入口**：vendor RPC 有 `fork/get_tree` 命令面、宿主有
   `restore_continuation` 只读接缝（ADR-0335/0337 三入口），但没有
   「从某一 turn 分叉出新会话」的 mutating 产品入口，也没有分叉对比；
4. **tier2 固定预算**：18KB 对饱和轮「默认少 2-3 件 tier2」（ADR-0339
   张力记录）——多相关域轮与单相关域轮同预算，相关域核心件可能被挤出；
5. **线上精度未 armed**：nightly real-provider 仍无 `LLM_API_KEY`
   secret；chaos 合成语料每类仅 3 例；
6. **哨兵义务**：v1.10.0 已发布、main 领先 2004 commits —— §3 六步评估
   义务再触发。

## Decision

1. **provider 切换事件归属（WP1）**：`record_provider_switch` 归属链
   = 显式参数 > RuntimeContext > `bind_out_of_band_scope` 带外作用域
   （读取器复用用量台账的 `current_out_of_band_session` 单一实现）>
   空串（绝不编造归属）。台账三桶计数：`attributed` /
   `unattributed` / `unattributed_by_design`（failback 是进程级恢复
   事实 —— review P1-1a 语义不变 —— 单列且**不进分母**）；
   `attributed_ratio = attributed / (attributed+unattributed)`，分母 0
   → `None`（不写假值）。消费面：pi-observability 端点 provider_switch
   块加性键 + 前端面板 + pi_doctor surface 域（JSONL 跨进程同口径扫描）。
2. **决策摘要去截断（WP2）**：`decision_log_summary` 改**分页全量**：
   `pages` 游标链（页 256 条、页数不限、页游标 `p0` 连续递增、尾页
   `next_cursor=null` 收口）；导入侧 `validate_bundle` 按游标链校验
   完整性（缺页/断链/计数矛盾 → ValueError → 端点 422）；`truncated`
   仅在显式 `max_entries` 限制时出现并带
   `truncation_reason=explicit_limit`（保尾语义不变）；旧 v1 包（无
   `pages` 键）向后兼容。
3. **会话分叉产品化（WP3）**：`POST /chat/sessions/{id}/fork {turn_id}`
   （`require_owned_session` + `get_current_user` 守卫；匿名在依赖层
   401）。服务层 `app/services/chat/session_fork.py`：新会话
   （`fork-<uuid12>`，Conversation 行立即落库、归属调用者）；检查点
   继承 = latest 检查点 `task.turn_id` 匹配（历史序列被
   `save_continuation_checkpoint` 原地覆写不保留 —— 缺席如实
   `absent + checkpoint_absent_for_turn`，不伪造恢复点），继承载荷按
   target 身份重算（sequence=1 / checkpoint_id / fingerprint）+ 加性
   `fork` 事实键；revalidate 对 **source** 世界状态核验（review P1-1：fork target
   恒空态，对 target 核验的 unchanged 是无证据断言）并复用恢复接缝词表
   （计划可续作 → `resumed` / 漂移 → `requires_replan` / unavailable →
   `blocked` 透传；`verdict` 从 map_verdict 派生 —— `unchanged` 仅在
   证据在场且相等时成立，证据缺席如实 `unknown`，不冒充）；用量起点
   清零（新 session_id 三账天然无行；成本不继承，source 分叉时刻用量
   仅作 `usage_baseline.source_at_fork` 披露）；决策日志
   `recovery_action=session_forked` 记分叉点与来源会话；同
   (source, turn) 幂等返回既有分叉（`idempotent=true`）；分叉元数据存
   `session-fork:meta`（fork 侧）/ `session-fork:index`（source 侧）
   alias；`HOST_FORK_ENTRIES` 增第 4 入口。分叉后两会话独立演进
   （各自治账、各自检查点 alias）。
4. **分叉对比（WP4）**：`GET /chat/sessions/{id}/fork-compare?other=`
   （只读；`other` 经 `verify_session_owner` 越权/缺席统一 404）。族
   判定：`fork_family_root`（有 meta → source，否则自身）相等才可比，
   否则 422 `fork_family_mismatch`（workflow compare 的
   RUN_WORKFLOW_MISMATCH 同款）。差异投影：各侧决策日志（分叉后新增
   —— fork 侧自身全部条目 / 族根侧取 ts ≥ 对侧 fork created_at 的秒
   截断下界）、用量与成本（含 `cost_delta_micro_usd`）、检查点状态；
   有界（决策条目尾窗 ≤64）、确定性。
5. **tier2 饱和轮自适应（WP5）**：`_enforce_schema_budget` 预算从固定
   18KB 改 `_tier2_schema_budget_bytes(n_relevant) = base +
   min(max(n_relevant-1,0)×2KB, +6KB)`（n_relevant = 本轮 fresh ∪
   declared 域数）。单相关域轮（canonical network_turn 等）预算 = base
   —— 逐字节零漂移；多相关域饱和轮按需扩容（相关域工具经既有确定性
   rank 优先装入，低相关粘性域自然让位）。回退开关：
   `TOOL_SCHEMA_TIER2_ADAPTIVE=0` → 固定预算；显式
   `TOOL_SCHEMA_TIER2_BUDGET_KB` 覆盖语义不变（固定，不叠加）。
   multi_domain 结构基线经门文档化命令显式重锚（36210→39459 chars，
   仅此一项；no_domain/network 基线不动、实测仍在其下）。
6. **线上精度采样管道就绪（WP6）**：armed 即生效 ——
   `test_continuation_real_provider.py` 新增 armed 用例
   `test_fallback_signal_live_sample_capture`（nightly lane 已指向该
   文件，secret 到位自动执行）：线上台账非空 → 线上样本落盘
   `planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md`（附读取说明）；
   台账为空 → 如实记录 `none_observed` 空态（不写假值）。
   `docs/PI_UPSTREAM_SENTINEL.md` §9 说明读取方式（`sample_source=live`
   时即线上精度；`none_observed` 非失败；chaos 兜底口径由 pi_doctor
   承担，不混装）。chaos 合成语料五类 ×3→×11（真实 provider 400 形态
   抄录，precision=1.0，55/55；`test_fallback_signal_precision` 逐类
   钉 ≥10）。
7. **哨兵复跑（WP7）**：`--from v1.8.0 --to main`（main `cd45ff1aa`
   领先 2004 commits）+ `--from v1.8.0 --to v1.10.0`（新发布 tag）；
   隔离构建 PASS、pi_doctor 六域 PASS（隔离 vendor=WARN 属预期）、契约
   测试 23 passed；协议四文档逐字节零 diff。不升 pin（`867444aa6`）、
   不动 floor（`v1.5.1`）；报告落 `PI_UPSTREAM_SENTINEL.md` §8。
8. **pi_doctor 扩展（WP8）**：surface 域新增
   `provider_switch_attributed_ratio`（无事件 → `unavailable`，不写假
   值）+ 三桶计数；continuation 域新增 `fork_seam`
   （supported / unavailable：fork/compare 服务函数 + 双路由在场探针，
   漂移 → WARN）。契约文档 `PI_RUNTIME_CONTRACT.md` 新增 §21（分叉 /
   对比 / 归属 / 自适应 tier2）；矩阵只改 C20 行 + §4.11。

## Alternatives Considered

- **复用 restore_continuation 做 fork**：其只读语义 + latest alias 校验
  无法表达「turn 时刻继承 + 落库新会话」——fork 服务复用其词表与
  revalidate 语义，但不调它本体（保持恢复只读纪律）。
- **让位帽方案（sticky-only 域 yield 字节）**：实测 rank 已相关域优先，
  让位只在相关域装不满 reserve 时咬合 —— 不清偿「饱和轮少 2-3 件」
  残余；改用预算随相关域数伸缩（审计建议 #1）。
- **fork 复制消息历史**：messages 无 turn_id 列、vendor tree 不可达
  （`--no-session`）—— 本波不复制消息，分叉的续作上下文 = 检查点投影
  （诚实披露 absent/mismatch），消息级复制留待 vendor 持久会话能力。

## Consequences

- 归属率是**通道覆盖率**指标：failback 不拉低它；误读为「切换质量」
  时应以三桶分列对照。
- 分页全量导出使超大日志的 export 体积不受 4096 上界约束 —— import
  侧 2 MiB 闸（413）仍在，超限是显式 operator 动作。
- fork 检查点继承依赖 latest alias：对「非最新 turn」分叉得到
  `absent`（历史不保留的事实）；恢复点保真需求应走 settle 时的
  检查点落账频率演进（本波不动）。
- multi_domain 结构基线上移是**显式决策**（门文档化命令 + PR 说明）；
  count 基线未动（55 ≤ 52+3 slack）。
- 上游 v1.10.0/main 无协议文档破坏性变化；`engines.node>=22.19.0` /
  `typescript=7.0.2` 属构建环境事实（隔离构建在 node v24 通过）。
