# DECISIONS — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

| # | 决策 | 理由 | 替代方案与放弃原因 |
|---|---|---|---|
| D1 | 归属链第三级复用 `bind_out_of_band_scope` ContextVar（读取器 = usage_ledger.current_out_of_band_session 单一实现），不新建 ContextVar | 审计确认：与用量台账同一读取器避免第二归属通道漂移；routing → usage_ledger 同包无循环 import；语义对齐（无绑定 → 空串不编造） | 新建 provider-switch 专用 ContextVar：两套作用域易各绑各的，消费方要绑两次 |
| D2 | failback 的设计性不归属单列 `unattributed_by_design`，不进 attributed_ratio 分母 | review P1-1a 既有语义（进程级恢复事实）；若进分母，纯 failback 时段 ratio=0.0 会误读为「通道失灵」 | 全事件进分母：指标语义混乱（把设计决定算成覆盖缺口） |
| D3 | WP2 不动 bundle version（保持 v1）：`pages` 为加性键，`decisions` 平面全量、`truncated` 仅显式限制出现 | 旧 v1 读面用 `.get()` 容忍加性键；import 侧对无 `pages` 键的旧包跳过游标校验（向后兼容） | 升 v2：会打断 12-10 已导出包的导入面，收益仅语义洁癖 |
| D4 | fork 不复制消息历史；分叉的续作上下文 = 检查点投影 | messages 无 turn_id 列；vendor tree 恢复 `--no-session` 事实不可达（§4.8 探针）；goal 的继承面明确是「检查点 + 用量起点」 | 复制 Message 行：需历史截断缝（新工程量）+ vendor 不可达使分叉会话在 Pi 侧无真实树 |
| D5 | 检查点继承仅匹配 latest `task.turn_id`；非 latest turn → `absent + checkpoint_absent_for_turn` | `save_continuation_checkpoint` 对已解析 ref 原地覆写 —— 历史检查点序列物理不存在；伪造历史恢复点违反诚实性红线 | 枚举 checkpoint refs 找历史序列：审计证实覆写语义下 refs 只有一个 |
| D6 | fork 幂等索引存 source 侧 `session-fork:index` alias（≤16 条）；meta 存 fork 侧 `session-fork:meta` | 同 (source, turn) 判重 O(1)；族判定（compare）由 meta.source 单向推导；session_data alias 是既有持久资源 | DB 新表：迁移成本 + 与 session 生命周期不同步（clear_session 不清 DB） |
| D7 | WP5 采用「预算随相关域数伸缩」（base + (n_relevant-1)×2KB，cap +6KB），放弃「sticky-only 让位帽」 | 实测证明 rank 已相关域优先，让位帽只在相关域装不满 reserve 时咬合 —— 不清偿 12-10「饱和轮少 2-3 件」残余；伸缩方案直接给相关域工具扩容 | 让位帽：行为上近似 no-op（test_sticky_only_domain_yields 失败即证据） |
| D8 | multi_domain 结构基线只抬 chars（36210→39459），count 基线与其余 case 基线不动 | count 55 ≤ 52+3 slack（旧基线仍守得住）；no_domain/network 实测仍低于旧基线（抬高会放松护栏） | STRUCTURAL_UPDATE_BASELINES=1 全量重锚：会把未变化 case 的天花板也抬高（实测 18683/34243 被写进去）——护栏放松，拒绝 |
| D9 | armed 落盘用例放进 `tests/integration/test_continuation_real_provider.py`（nightly lane 已指向该文件） | 边界禁改 `.github/workflows/**`；该文件是 armed lane 的唯一 pytest 目标 —— secret 到位即自动执行，管道「零 workflow 改动」生效 | 新增独立测试文件：lane 不跑它，armed 不生效 |
| D10 | chaos 语料按分类器真实词表改写样本文本（保持真实 provider 形态、自然携带提示词） | 分类器词表（_CONTEXT_HINTS/_SCHEMA_HINTS）来自真实上游 400 形态；语料的职责是钉住分类器，不是发明分类器覆盖不了的新形态 | 改分类器词表：扩词表属行为变更，超出 chaos 扩容边界 |
| D11 | pi_doctor 归属率从 JSONL 跨进程扫描（与 provider_switch_count 同源） | doctor 独立进程台账恒 0 —— JSONL 才是跨进程事实源；三桶口径与 routing 台账对齐 | 进程台账：doctor 进程恒 unavailable，指标永远出不来 |
| D12 | `agent_pi_bridge.py` 零改动 | 归属通道复用既有 out-of-band reader；HTTP 路径已绑 RuntimeContext（审计 A.1/A.3）——bridge 侧无需要改的绑定点；与 P1 的债务基线分区冲突归零 | 最小改动原则下仍无需改动（结论非妥协） |
