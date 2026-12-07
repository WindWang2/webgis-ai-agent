# REVIEW — GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP

- Reviewer：独立只读对抗 subagent（与实现者不同上下文，只读全 diff
  `c8b93d7b4..HEAD`，覆盖 strict 门正确性 / 扩展回落状态机 / 用量账本 /
  项目聚合 / 契约 / 测试质量 / 边界 / 文档一致性）
- **结论：ACCEPT-AFTER-FIXES（全部 P0/P1 已清偿，reviewer 报告原样存档于
  本文件末尾）**
- 计数：P0 ×2 / P1 ×2 / P2 ×11 / P3 ×1
  （P0-2 与 P1-2 为实现者自查发现并在 reviewer 运行期间先行修复；P0-1
  与 P1-1 为 reviewer 独立发现——两条同属「键面漂移 + 测试播种形状与
  真实写入面不一致」盲区）

## P0 — 全部清偿

- **P0-1（reviewer 发现）budget_admission 的 oob 合流读了写入面永不产出
  的 `"total"` 键** → 生产行上 `cumulative_out_of_band` 恒 0（宽松侧失
  效：预算低估带外用量）。修复：admission 改为与 `out_of_band_usage_totals`
  同口径的**四分项求和**（input+output+cacheRead+cacheWrite；
  reasoning⊂output、cacheWrite1h⊂cacheWrite 不另加）；`_oob()` fixture
  去掉手写的 `"total"` 键（真实 persist 形状）；新增形状锁
  `test_admission_counts_real_persist_shape`（经真实
  `persist_out_of_band_record` 路径落行 → 断言行内无 total 键 + oob 分量
  == 400 == cumulative）。
- **P0-2（实现者自查，reviewer 复核通过）usage-summary HTTP 契约键面静默
  假零**：聚合内部键（`input/output/cacheRead/cacheWrite/total`）≠
  `UsageTotals` 契约键（`*_tokens`），`extra="allow"` 会把错键静默收进
  extra、typed 字段留 0；`pi_side_available_sessions` 恒 0。修复：路由层
  显式键面映射（`_TOTALS_KEY_MAP` / `_to_response`，notes 提取 pi_side）；
  路由测试种子真实数据锁 520/360/140/20 分项 + groups 键。提交 7317ad8dd。

## P1 — 全部清偿

- **P1-1（reviewer 发现）project_usage_summary 的 Pi 台账合流键面错位**：
  `_merge_usage_totals` 只读 `cacheRead/cacheWrite`，Pi snapshot 键面为
  `cache_read/cache_write` → Pi 侧 cache 分项静默丢账、total 缺项。修复：
  `_merge_usage_totals` 双词表兼容（任一侧键在即取值）；新增形状锁
  `test_project_summary_merges_pi_cache_components`（播种 ledger 含非零
  cache_read/cache_write → 断言合流 totals 分项齐备 + notes.pi_side）。
- **P1-2（实现者自查）unattributed 行漏出路径核查**：三条查询面
  （`out_of_band_usage_totals` / admission oob / session merged_totals）
  均按 `session_id == 真实id` 过滤，`session_id=""` 天然排除；唯一消费面
  是 `unattributed_calls` 计数（reviewer 独立复核同结论，并确认无主行
  幂等键无系统性跨会话碰撞）。

## P2 — 5 条清偿、6 条披露归属

- **P2-5 清偿**：扩展回落一次性闸移到**实际剥除成功后**置位（候选为空 /
  getActiveTools 异常不再烧本 turn 回落额度）；`node --check` + 回落
  套件 5 过。
- **P2-6 清偿**：§17 与 index.mjs 头注的「第二次尝试即无 strict 负载」
  改条件句（retry 词表无 400——纯 strict 400 剥除态保证下一 turn 不复
  现）；`record_vendor_strict_fallback` docstring 补 attempt=2 的 vendor
  语义（P2-7 一并清偿：「剥除后的下一次请求构建即非 strict」，非「重试
  已成功」）。
- **P2-1/2/3/4 清偿（notes 披露）**：`unattributed_scope="global"`、
  `pi_side.unwindowed=true` + `pi_side.group_key`、
  `tokens_split_on_truncation`。
- **P2-10 清偿**：.env.example 示例行补「kill-switch 值 / =1 强制开 /
  留空=缺省启用」三态注明。
- **P2-8/P2-9 披露归属**：stderr 12 名单 ×600 字符正则上限的耦合（当前
  实测最坏 501<600 安全，长名工具组超限 → 整行不采信的丢账面）与 aware
  cutoff × naive created_at 列的窗口边界漂移（仓库既有约定，非本波引入）
  —— 记录于 DECISIONS D6，不改行为。
- **P2-11**：atlas preview-grid 行为 master 既有漂移收拢，PR body 披露
  （信息项）。

## Oracle 偏差记录（非 review 项）

- **strict_ratio 94.8% < 任务书 98%**：前提证伪（DECISIONS D2——剩余 35
  个 fallout 的违规即语义本体，翻转必须删约束，与 C20 红线互斥；P4 自身
  收敛上界估算 95.7%~95.9% 与本波算术一致）。
- **注解 4 工具 / 3 族 < 任务书 ≥25 工具**：同上；族数满足，工具数为
  诚实上界。

## Reviewer 原始报告要点存档（全 7 面结论）

1. strict_upload 门正确性：**通过**（对照 vendor constrained-sampling.ts
   全 throw 形态，门=clean∧无裸object 与 vendor 语义无已发现缝隙；
   672/637/458/179 数字精确对账，propose_plan 因 args 投影被门正确排除）。
2. 扩展回落状态机：**通过**（registerTool=Map.set + getActiveTools 生产
   链路存活；suppressed 进程即焚 + engaged 逐 turn 复位，交错 turn 幂等；
   kill-switch 只闸回落不闸 opt-in 语义正确）。
3. 用量账本：**通过**（unattributed 三面无漏出；三源互斥无双计已证；
   多 worker best-effort 已披露）。
4. 项目聚合：骨架通过（缺陷即 P0-1/P1-1 与 P2 披露项）。
5. 测试质量：真行为锁（node 子进程真实扩展 / 真实 persist 路径 / 新旧
   admission 逐键等价 / manifest 双闸）；唯一缺陷为播种形状盲区（已修）。
6. 边界：**全部零触碰**（agent_pi_bridge/workflow_runtime/migrations/
   frontend/CHANGELOG/.github/build 脚本/vendor gitlink）；index.mjs
   加载期无新副作用。
7. 文档一致性：ADR-0332 ↔ manifest 实测 ↔ 矩阵 C20/§4.7 ↔ pi_doctor 口
   径全部互洽（唯一措辞问题 P2-6 已清偿）。
