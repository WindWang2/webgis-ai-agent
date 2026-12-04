# PLAN — GOAL-20261129-04 可执行制图验收、诊断修复与用户可控成图 Harness

状态：骨架已定，file:line 细节待子代理 A 代码地图回填（DECISIONS.md 记录裁决）。

## 北极星

把 #2295 的「只读验收报告」升级为「可解释、可预览、可安全应用、可撤销、可重新渲染验证的修复事务」：
finding → typed remediation candidate → bounded plan → preview → transactional apply（MapSpec CAS）→
re-render → acceptance diff → export verify（lineage 承载回执）。UI（AcceptancePanel 扩展）与 Pi
（acceptance_tools 扩展）双入口同一服务面。

## 工作包 → 验收 → 依赖

### WP1 证据绑定 remediation candidate（依赖：#2295 finding 模型）

- 新建 `app/lib/cartography/remediation_planning.py`（纯函数，无 IO）：
  finding → `RemediationCandidate`（typed：repair_class / capability_ref / evidence_grade /
  preconditions / impact / risk / expected_invariants / requires_user / unsupported 原因）。
- 分类映射：组件缺失→add component mutation；遮挡/布局→move/resize/reorder；表达不合格→
  opacity/visibility/contrast（AUTO_SAFE 优先）；导出不一致→re-export 策略；科学口径/数据缺口→
  needs_user 或 unsupported（绝不自动改）。
- 验收：每个 finding 类别至少一条红测（无候选/无效能力/unknown 证据不得产出 actionable 候选）；
  property 测试（候选必须引用真实 mutation op id，经 mutation registry 校验）。

### WP2 反馈循环（依赖 WP1；补 #2295 跟进项①帧 fingerprint）

- 帧级证据生产通路最小补充：`frontend/lib/cartography/frame-observation.ts` 补报真实可校验 spec
  fingerprint（沿既有观察通道，非客户端任意字符串）——先证实 G25 缺口仍在，再最小修。
- `remediation_planning` 消费最新 acceptance report + render observation；plan 输入绑定
  (session_id, revision, cartographic_fingerprint)；stale 即拒绝。
- 验收：unit 契约测试；观察通道集成测试（观察带 fingerprint → 投影 frame 行不再恒 unknown）。

### WP3 安全修复计划与事务执行（依赖 WP1/WP2）

- 新建 `app/services/cartography_remediation.py`：bounded plan（依赖排序/同类去重/冲突裁决/
  最大迭代=既有上限）、preview（before/after MapSpec 形状投影，不落库）、apply（expected_revision
  +授权+幂等 operation_id+单次 atomic CAS）、拒绝路径（无写权/证据过期/用户锁冲突/plan stale）。
- 用户锁/手动组件优先；undo 走既有 agent_undo 权威快照，不回滚并行合法编辑。
- 验收：锁冲突/stale CAS/重复 apply/取消/无权限红测；undo 保序测试；预览不改持久态证明。

### WP4 重新验收与导出（依赖 WP3；补 #2295 跟进项②verify-artifact 落 lineage）

- apply 成功 → 触发真实渲染证据 → acceptance diff（resolved/new/regressed/still_unknown）；
  有限循环（无进展/预算/用户锁即停，给出可选下一步）。
- verify-artifact 回执经既有 lineage 机制持久关联（artifact fingerprint/checksum/format/revision），
  用户重开可查验收状态；不持久化整图、不伪造报告。
- 验收：resolved 判定必须有新 evidence（非「工具成功」）；导出 verified 必须真实字节实测；
  跨格式量纲/文本/图例对照测试；degraded 必须带理由。

### WP5 UI + Pi（依赖 WP3/WP4）

- AcceptancePanel：按问题定位、候选建议、before/after 预览、应用/应用安全项、拒绝/锁定、撤销、
  重检、验收历史与证据查看；键盘焦点+无障碍+zh/en+视口。
- Pi：`webgis_map_remediation_plan` / `webgis_map_remediation_apply`（inspect 已有）——refs-only、
  bounded receipt、dispatcher 唯一入口、权限层级 inspect<plan<apply。
- Agent 解释选择理由/证据位置/不可自动修原因。
- 验收：vitest 组件真渲染；registry 门；tsc/eslint；权限负测。

### WP6 真实旅程（依赖全部）

- J1 成都小学全链：真实 Pi stub + browser + backend；候选采纳→专题层+图例可见→人为遮挡→
  验收→预览→采用→新 revision→真实重渲染→diff→PNG/SVG/PDF 导出实测字节。
- J2 用户锁标题/移动图例：Agent 只修其他；stale CAS 拒；undo 保持后续用户编辑。
- J3 对抗：数据口径不一致/导出损坏/遮挡/缺数据/unsupported renderer/伪造 fingerprint/重复 apply/
  取消/重启/跨租户；空地图不得 verified。
- J4 mock UI 与生产真链分别报告；真链不得以 mock 验收代替。
- 性能：loop 时延/mutation 数有界证明。

## 预算分配（3 亿 tokens 规模，动态调整）

基线/设计 3000 万；核心契约/算法 8500 万；双入口和持久化 7500 万；真实旅程/压力/对抗 6500 万；
独立 review/fix/review 与文档 4500 万。

## 提交策略

每 WP 一个可运行纵向切片 commit；message `feat/fix/test(docs)(cartography): ...`；
planning 台账随切片更新。
