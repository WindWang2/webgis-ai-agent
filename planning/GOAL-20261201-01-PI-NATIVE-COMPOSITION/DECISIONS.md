# DECISIONS — GOAL-20261201-01-PI-NATIVE-COMPOSITION

## D1 (2026-12-02) vendor pin 不升级

WP01 实测：上游最新 stable = v1.7.0（2026-11-27 发布，gh api releases），与本线 pin
`fb0fe823539f6d04850f6e34748c01f01f212e1f` 一致；无新 stable。pi_doctor 全 PASS
（含 live rpc probe，capabilities 16/16）。结论：**不升级、不重建 vendor**，保持 pin。
（若后续 v1.8.0 stable 发布且本线无消费需求，仍不升级 —— 遵循「无必要保持 pin」。）

## D2 (2026-12-02) 组合执行的主战场在宿主侧，不动 vendor

上游事实（vendor v1.7.0 源码证实）：
- 嵌套调用事件带 `parentToolCallId`，id 形如 `<parentId>/<n>`（nested-tool-calls.ts:187-192）
- 父 toolResult message_start 带 **bounded、lossy** `nestedCalls` 摘要
  （maxCalls 256 / 8KB args per call / 32KB total / 500c error / complete:false 标记丢失）
- **嵌套结果不持久化**（nested-tool-calls.ts:238）；usage 汇总进父 usage
- codemode = QuickJS 沙箱（无 fs/network/timers/Node API），timeout/memory/workers/输出 token
  已有上游硬帽；脚本不可调 codemode（model-only exposure）
- 上游**没有**：跨嵌套树聚合预算、依赖图、结构化父子 receipts、每子调用成本归集
→ 本线补：宿主侧组合资格（WP02）、typed 子调用语义与父子对账（WP03）、聚合预算（WP04）、
副作用授权（WP05）、父子证据投影（WP06）、可复用组合产物（WP07）。全部经既有
dispatch/journal/ABI 加性投影，不建第二调度器。

## D3 (2026-12-02) 组合预算只能收紧不能放宽

上游已有硬帽（codemode timeout/memory/workers/output；嵌套 256 calls/8KB/32KB）+ 宿主
turn 预算（stall 120s / turn 300s / TOOL_TIMEOUT_S+5s）。组合预算（深度/子调用数/并行度/
输出 bytes/耗时）作为**收紧层**叠加，禁止超过任何既有帽。详见 PLAN.md WP04。

## D4 (2026-12-02) 父子关系来源：vendor id 约定，不从模型叙述猜测

vendor v1.7.0 保证：嵌套调用 toolCallId = `<parentToolCallId>/<n>`（nested-tool-calls.ts:187-192），
事件流显式携带 `parentToolCallId`（mapper 已加性投影 `parent_tool_call_id`）。宿主在
`_dispatch_tool_bound` 用 `re.fullmatch(r"(.+)/(\d+)", call_id)` 解析 + **父 id 必须已在
tracker 注册**才认定嵌套；否则按顶层处理（不伪造父子）。深度 = id 中 `/` 段数（纯派生，
mapper/前端免查 tracker）。

## D5 (2026-12-02) 组合资格分类（WP02）

封闭分类（派生自 descriptor，单一事实源 ToolRegistry）：
- `read`：side_effect ∈ {pure, deterministic_compute, cacheable_read} → 组合可调
- `output`：artifact_creation → 组合可调（ref 铸造是组合的传递机制）
- `interactive`：G29 封套工具（已知集 webgis_user_decision）→ 组合可调（host 中介）
- `mutating`：state_mutation / external_side_effect / destructive → **nested 拒绝**
  （typed `MUTATING_NESTED_REJECTED`，指引顶层直呼走既有 tier/confirm/proposal 闸）；
  顶层行为零变化
- `blocked`：tier>=3 / EXTERNAL_UNAVAILABLE / 非 model_visible / 未知 → 拒（既有闸序不变）
理由词表封闭：TIER3/EXTERNAL_UNAVAILABLE/NOT_MODEL_VISIBLE/SIDE_EFFECT_*。
annotations 仍只是提示（红线不动）。

## D6 (2026-12-02) 预算帽（WP04，默认=收紧层；env 可再收紧）

- `PI_COMPOSITION_MAX_DEPTH` 默认 3（硬上限 8）
- `PI_COMPOSITION_MAX_CHILDREN` 默认 32/根（硬上限 128 ≤ vendor 256）
- `PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES` 默认 256KB（硬上限 1MB）
- `PI_COMPOSITION_MAX_WALL_S` 默认 240（硬上限 = min(PI_TURN_TOTAL_TIMEOUT, TOOL_TIMEOUT_S)）
env 值超过硬上限时取硬上限（只能收紧）。超限 = typed 拒绝新子调用
`COMPOSITION_*_EXCEEDED`，不打断已运行分支；收尾 `composition_summary.incomplete+reason`。

## D7 (2026-12-02) receipts：复用既有账本，不建第二真相

- tracker 是 per-turn 进程内派生态（来源 = dispatch 回调 + vendor id 约定），随
  `_cleanup_turn_state` 清理；非持久账本。
- journal 重建路径：kernel `begin_step`/tool evidence 事件的 `detail`（≤2KB dict）
  增加 composition 子对象（additive），让崩溃后/跨 pod 的组合摘要可从既有
  turn_journal 重建（resume/diagnostics 消费），不加新 event kind。
- resultAbi：`details.resultAbi.composition` 加性键（有界；超 4KB 预算先裁 composition）。
- task_complete：`composition_summary` 加性键（经 turn_stats lambda 注入，mapper 纯投影）。
