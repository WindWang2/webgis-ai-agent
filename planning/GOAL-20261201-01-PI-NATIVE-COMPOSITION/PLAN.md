# PLAN — GOAL-20261201-01-PI-NATIVE-COMPOSITION

状态：v1 草案（explorer A/C 证据已回来；B 报告回来后细化 dispatch 挂点）
基线：`bdda4a03c`，pin `fb0fe823`（v1.7.0，不升级 — DECISIONS D1）

## 架构总纲

**不新建第二调度器/注册表。** 组合 harness = 宿主侧加性层，钉在三个既有接缝：

1. **回调入口**（`dispatch_tool`，agent_pi_bridge.py:499）：从 vendor 嵌套 id 约定
   `<parentId>/<n>`（vendor nested-tool-calls.ts:187-192）解析父子关系 → per-turn
   CompositionTracker 记账 + 预算 admission。
2. **事件面**（`map_event_to_sse`，pi_event_mapper.py）：既有
   `parent_tool_call_id` 加性投影之上，补组合聚合字段（depth/children 摘要/预算）。
3. **结果面**（`pi_result_abi.py` + SurfaceReceipt 风格 receipt）：父子证据的 typed
   有界投影（resultAbi.composition 加性键 + turn 级 composition_summary）。

单一事实源不变：ToolRegistry（执行）、turn_journal（事件）、dispatch cache（结果
rendezvous）、ToolDispatchService（闸序）。新代码只是视图/记账/admission。

## 模块布局（全部新增文件，除非注明接线）

```
app/services/chat/pi_composition/
  __init__.py
  tracker.py        # CompositionTracker：per-turn 父子树、预算记账、typed 拒绝因
  eligibility.py    # WP02：descriptor → 组合资格分类 + typed eligibility reason
  budgets.py        # WP04：聚合预算帽（深度/子调用数/并行/bytes/耗时）+ partial 语义
  receipts.py       # WP06：父子证据投影（resultAbi.composition + turn summary）
tests/unit/test_pi_composition_*.py        # tracker/eligibility/budgets/receipts 纯单测
tests/integration/test_pi_composition_journeys.py  # WP09 六类旅程（PI_JOURNEY_E2E=1）
```

接线点（共享文件最小 append）：
- `app/agent_pi_bridge.py`：`_dispatch_tool_bound` 入口处 nested id 解析 + tracker
  admission/记账 + 拒绝路径（typed）+ tracker 清理（`_cleanup_turn_state` 邻接）。
- `app/services/chat/pi_event_mapper.py`：step_start/step_result 组合聚合字段（加性）。
- `app/services/chat/pi_result_abi.py`：envelope `composition` 加性键（预算内收缩序）。
- `frontend/lib/chat/message-reducer.ts` + `frontend/components/chat/tool-call-card.tsx`：
  组合分组摘要/展开（WP08，复用既有 parentStepId 子行）。
- `docs/PI_RUNTIME_CONTRACT.md` §14 + `docs/PI_UPSTREAM_COMPAT_MATRIX.md` §9（WP11）。

## 工作包→验收

### WP01 上游审计 ✅（完成）
- v1.7.0=最新 stable；doctor live probe PASS；16/16 capability。
- 嵌套/发现/cancel/compaction 消费矩阵 → explorer C 报告（planning 留档摘要）。

### WP02 组合资格（非新 registry）
- `eligibility.py`：从 descriptor 派生四类：`pure_read`（pure/deterministic_compute/
  cacheable_read）、`deterministic_compute`、`interactive`（G29 封套工具）、
  `mutating`（state_mutation/artifact_creation/external_side_effect/destructive）；
  tier>=3 / EXTERNAL_UNAVAILABLE / 非 model_visible → `not_composable(reason)`。
- 输出 typed `EligibilityReason`（封闭词表）；annotations 只作提示不作授权。
- 消费方：tracker 的 nested admission（WP03/04/05）、`list_available_tools` 的加性
  资格段（有界）。
- 不做：schema 语义级「缺输入」推断（诚实缺席 —— reason 只到「side_effect/tier/status」粒度，
  输入完整性仍由 dispatch schema 校验负责）。

### WP03 typed 子调用语义
- 嵌套判定：toolCallId 匹配 `^.+/\d+$` 且父 id 存在于 tracker（vendor 保证格式；
  格式不匹配 → 顶层调用，零行为变化）。
- tracker.register_child(parent, child, name)：深度=父深度+1；记录 start 时间/名称。
- 边界路径（红测先行）：无 start 的 end（C17 abort 批尾）、重复 end（既有
  `_seen_tool_end_ids` 去重之上，tracker 侧幂等）、迟到回执（既有 verifiedTurn
  守卫之上）、未知父（→ 按顶层处理 + 计数披露，不伪造父子关系）、深度超限。
- ref 传递：子调用结果 ref（geojson/result）经既有 dispatch cache → 后续调用参数
  引用同一 ref（既有 ref 校验负责所有权）；组合内失败不伪造默认值：依赖失败时
  tracker 标记 branch failed，兄弟只读分支可继续（披露 partial）。

### WP04 组合预算
- 帽（全部 ≤ 既有硬帽，env 可再收紧不可放宽）：
  - `PI_COMPOSITION_MAX_DEPTH`（默认 3，≤ vendor 无限深 → 收紧）
  - `PI_COMPOSITION_MAX_CHILDREN`（默认 32，≤ vendor 256）
  - `PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES`（默认 256KB，仅计 dispatch 缓存命中
    的 step_result 瘦身后 payload）
  - `PI_COMPOSITION_MAX_WALL_S`（默认 ≤ min(PI_TURN_TOTAL_TIMEOUT, TOOL_TIMEOUT_S)）
- 超限 → typed `COMPOSITION_BUDGET_EXCEEDED`（拒绝新子调用，不杀已运行分支）+
  收尾披露 `composition_summary.incomplete=true + reason`。
- 取消：既有 turn CancellationToken/abort 扇出已覆盖（dispatch 层共享 token）；
  tracker 只需在 terminal 时把未完成子调用标 `cancelled`（诚实状态）。

### WP05 副作用授权
- nested（depth≥1）调用 `mutating` 资格工具 → 默认 typed 拒绝
  `MUTATING_NESTED_REJECTED`，指引：顶层直呼（走既有 tier/confirm 闸）。
- 合法豁免：同一 turn 内已有经 G29 `confirm` 封套的用户授权（envelope_id 绑定
  tool_call + expiry），tracker 记授权引用后放行；授权不可跨 turn。
- 顶层调用行为零变化（既有 proposal/confirm/CAS 权威不动）。

### WP06 组合证据
- `receipts.py`：`composition_envelope(tracker_entry)` → 有界投影
  `{parent, depth, children:[{id,name,status}]≤8, counts, incomplete, reason}`。
- 挂点：resultAbi 加性键 `composition`（子调用行 own envelope；父调用 envelope 带
  children 摘要）；`task_complete` SSE 带有界 `composition_summary`（由 tracker +
  turn_journal 重建）。
- journal：复用既有 step 事件（tracker 不落第二账本；摘要可从 journal+内存重建；
  进程死后按既有续作契约走 journal，不复活 tracker）。

### WP07 可复用组合产物
- composition receipt 的 refs 即复用凭据；新 turn 引用旧 ref → 既有 ref lifecycle
  校验（失效 → typed 提示）。
- 「补做失败子步骤」：tracker/journal 的 per-child status 已可查；模型经
  `list_available_tools`/receipt 读到失败子步骤 → 重新调用对应工具（既有幂等
  去重按 (tool, args)，重试相同 args 会被 `repeated` 短路 → 需验证语义并对
  retry-after-failure 放行——实现时确认 dedup 仅对成功结果）。
- 不自动保存 JS 为 skill（红线）；不建平行 model registry。

### WP08 对话工作台
- tool-call-card：组合组（父行 + 子行）显示聚合徽标（n 子调用 / 失败数 / partial）；
  默认折叠子行，展开逐行；zh/en i18n append；a11y 复用既有 chain 按钮。
- 取消：组合运行中用户停止 = 既有 turn abort（按钮已在）；「停止单个子任务」
  不可伪造（vendor 无 per-nested-call abort → 不提供按钮，诚实披露）。

### WP09 旅程（PI_JOURNEY_E2E=1，真实 vendor+真实 dispatch+stub LLM）
J1 成都三区小学（手算 oracle 4/7/9）经 codemode 组合：map_intent → boundary → poi
→ codemode 内聚合 → 图层 → 成图。J2 缓冲→空间查询→分组统计（ref 依赖链）。J3 并行
两只读候选一失败 → partial 披露。J4 写入 domain proposal：拒/准/并发/CAS stale。
J5 generation 换代或撤销 → 嵌套调用回执失效。J6 断线重连/预算中止后 ref 复用、
重放不重复执行。J7 纯文字 fallback 对比（native vs fallback 披露）。
（J1-J2 为「至少六类」主轴；J3-J7 覆盖边界。）

### WP10 安全与性能
- 对抗矩阵：越权 nested 调用（tier>=3/destructive）、跨会话 ref、伪造 nested id
  格式、重复/迟到回执、注入 marker、预算炸弹（深嵌套/巨输出）、快速小调用洪水。
- 性能：普通 vs 组合（1/5/20 子调用）P50/P95 + TTFT/settle/cancel；帽对照。

### WP11 文档
- PI_RUNTIME_CONTRACT.md 新 §14「组合执行」；COMPAT_MATRIX §9（C13 消费深化记录）；
  env 变量表；回滚 = env 关闭（PI_COMPOSITION_* 默认值与 kill switch）。

### WP12 终验
- ci-local --fast + 相关 full lane；六旅程绿；R1/R2 独立 review；PR。

## 明确不做
- 不建第二 registry/调度器/journal/预算账本；不写 vendor；不升级 pin；
- 不做 schema 级输入完整性推断；不做 per-nested-call abort 按钮伪造；
- 不碰 #2314 属性表文件；不动 domain 算法/MapSpec 语义。
