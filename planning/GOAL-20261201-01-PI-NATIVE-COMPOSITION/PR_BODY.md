# feat(pi-gis): native compound GIS execution, bounded nested evidence and controlled composition harness

GOAL-20261201-01｜01-PI-NATIVE-COMPOSITION

## 用户旅程

1. **复合分析任务**（「用脚本把成都三区小学先取边界、再查 POI、聚合后成图」）：
   模型经原生 `codemode`（QuickJS + `ctx.executeTool`）在一个脚本里连续调用真实
   GIS 工具；宿主逐子调用追踪 parent/child、预算与结果 ref，`task_complete`
   携带 `composition_summary`，对话工作台父工具行显示「N 个子调用」徽标。
2. **失败/取消**：某子调用失败（schema/ref/budget）或整轮取消时，证据如实
   （failed/cancelled/unknown_completions），不伪造成功；同参重试失败子步骤合法。
3. **副作用授权**：嵌套调用写入类工具被 typed 拒绝（`MUTATING_NESTED_REJECTED`），
   指引顶层直呼 —— 既有 tier/confirm/proposal/CAS 闸序零变化。
4. **跨轮复用**：续作检查点携带组合事实（从既有 turn_journal 重建），下一轮可
   补做失败子步骤、复用已完成 ref。

## 基线 / 最终

- baseline master：`bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`
- vendor/pi pin：`160000 commit fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，
  上游最新 stable，**不升级**；pi_doctor live probe 全 PASS，interop floor v1.5.1）
- 分支：`zcode/goal-pi-native-composition-20261201-20261201T162524Z`
- 最终代码冻结 HEAD：`d7dcd6fb1`（独立终审确认；此后分支顶部仅 planning/docs
  提交，代码零变化）

## 设计决策（复用 / 排重 / 主权）

- 单一事实源不变：ToolRegistry（执行）/ ToolDispatchService（闸序）/
  turn_journal（事件）/ dispatch cache（rendezvous）/ resultAbi v1。新增
  `app/services/chat/pi_composition/` 只是宿主侧**加性**层（资格视图、per-turn
  tracker、预算收紧、receipts 投影）—— 不建第二 registry/调度器/账本。
- 组合执行本体由 vendor codemode 承载（C13），宿主不自造执行循环；嵌套父子的
  唯一来源是 vendor id 约定 `<parent>/<n>`（vendor 构造，模型不可指定），
  **未知父→本地 provisional 占位**（fail-closed：nested 闸生效），跨会话伪造
  父不读任何他会话数据。
- 排重：#2314（open，属性表）55 文件零交集；#2313（epoch）/ #2301（continuity）/
  #2298（v1.7.0）/ #2290（QoS）不动；新增续作 `composition` 键为加性可选。
- 顶层调用行为零变化：组合预算只约束嵌套；`PI_RESULT_ABI=0` 时不挂
  composition；无嵌套活动时 `composition_summary` 键缺席。

## 兼容 / 迁移 / 回滚

- 无 DB migration、无 schema 变更、无字段改名。
- 新 env（只能收紧，超上限夹回，`≤0` 不可关闭）：
  `PI_COMPOSITION_MAX_DEPTH`（默认 3，硬上限 8）、`PI_COMPOSITION_MAX_CHILDREN`
  （32 / 128）、`PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES`（256 KiB / 1 MiB）、
  `PI_COMPOSITION_MAX_WALL_S`（240 / 300）。
- 回滚 = revert commit；无持久状态需要清理（tracker 进程内、随 turn 回收）。

## 测试（本地实测，艺术性数据见 planning TESTS.md）

- 新增：87 项 Python 测试（43 组合 tracker/资格/预算/双源/provisional/journal
  重建、27 mapper、9 真实 dispatch 集成、7 对抗、2 续作），6 项前端 vitest
  （reducer+组件），1 个真实 vendor 旅程套件（7 段：J1-J6 + 纯文本 + 负面控制）。
- 回归：`tests/unit -k pi_` 1181 passed（4 项既有失败 clean-base 复现）；
  epoch/g29/stub 邻接旅程全绿；前端 `test:ci` 失败集合与 clean base **完全一致**
  （12 文件/52 项，均既有；新增 6 项测试全过）。
- 既有失败（clean base 同命令同集合复现，非本线）：ruff 25（测试文件 F401 等）、
  mypy 1（tenancy）、debt ratchet（god modules 超 slack）、dependency bounds
  （pypdf lock 漂移）、`test_response_model_coverage`、`test_brief_tools` 7、
  `test_pi_abi_adversarial::kill_switch`、`test_pi_surface_metrics::golden`、
  `j28-query-views` typecheck（#2314 线文件，不在本线 diff）。
- 性能（宿主开销，非端到端）：20 子调用树 register+complete p50≈16µs、
  summary p50≈11µs、envelope p50≈5µs、summary JSON 375B（2 KiB 预算内）、
  classify≈6µs/次。

## 独立审查

- R1（未实现代码的独立 reviewer，冻结于 `272ebba56`）：0 P0 / 0 P1；
  4 P2（代理身份 race、journal 重建误报 incomplete、顶层叶子组合键、文档
  矛盾）+ 6 P3（死代码、docstring、节点帽、key 一致性、blocked 误报、输入闸
  记账）—— 全部修复并复测（`9f25a0f98`）。
- R2（复核 R1 修复，`272ebba56..9f25a0f98`）：十项全部 FIXED；新增 4 项
  （bench 引用已删 API、空测试、legacy 别名未归一、逐出顺序）—— 全部修复
  （`d7dcd6fb1`），短批 86 passed + 旅程 1 passed。
- 最终 reviewer（冻结 HEAD）：见终审记录（REVIEW.md）。

## 风险 / 未完成（诚实披露）

- 无 per-nested-call abort（vendor 未发布）：UI 不提供「停止单个子任务」按钮，
  只能停整个 turn。
- 嵌套结果不持久化（vendor 语义）：证据仅 refs/计数/状态。
- 嵌套写入一律拒绝（不提供组合内确认豁免）——顶层既有授权面是唯一写路径。
- 端到端 1/5/20 子调用延迟未做独立基准（vendor/LLM 主导），只有宿主开销数据。
- 旅程口径：组合旅程用**内联合成 3 点 GeoJSON + 手算 oracle**（buffer/统计，
  非硬编码结果）；「成都小学分布」顶层真实数据旅程仍由既有
  `test_pi_stub_llm_journeys.py` 覆盖并回归通过。J5（depth 2）为诚实标注的
  模拟（vendor 不允许 codemode 嵌 codemode），使用真实 HTTP 回调/turn token/
  tracker。

CI: not_waited
