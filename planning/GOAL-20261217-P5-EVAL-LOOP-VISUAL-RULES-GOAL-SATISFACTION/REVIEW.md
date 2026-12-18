# REVIEW — P5 独立对抗审查与清偿记录

## 初审

- Reviewer：独立只读 adversarial review subagent `bf3868e0`（与实现分离）。
- 初审结论：无 P0；**P1 ×2 / P2 ×3 / P3 多项**，结论为 FIX-FIRST。

### P1-1：eval-evidence API 的 L5 不做 revision staleness 检查（已清偿）

**原问题**：`_goal_projection`/`_load_eval_inputs` 未把 `map_product.checked_revision` 与 `map_state._cartographic_mutation_revision` 传入 L5 投影；旧代次 satisfied report 可以继续渲染为 pass。

**修复**：

- `app/api/routes/eval_evidence.py` 读取当前 mutation revision，并以 `checked_revision` 作为 source revision 调用 `project_goal_satisfaction_l5`。
- revision 不可证明 → `unproven_goal_report_revision`；不匹配 → `stale_goal_satisfaction_report`；两者均为 `not_evaluated`，stale pass/fail 都不得认证当前代次。
- `app/lib/harness/goal_verification/l5.py` 把 revision 证明改为强制前提，不再因双侧 None 放行。
- 生产链路补齐 provenance：completion pipeline 写入 `checked_revision`，cartography runtime 的 reader 暴露 `source_revision`，PiAgentHarness 从 state snapshot 读取当前 mutation revision。

**证据**：`tests/unit/test_eval_evidence_api.py` 中 stale/unproven API 用例；`tests/unit/test_goal_satisfaction_l5.py` revision 用例；含 reconcile 回归的 backend 定向子集两遍均 `109 passed`。复审确认 **FIXED**。

### P1-2：L2-L4 与 visual endpoint 不校验当前代次 fingerprint（已清偿）

**原问题**：`cartography.mapspec_fingerprint` 是旧指纹时，`product_ref="current"` 仍返回旧规则视觉证据、旧 cap/score 与旧 L2-L4 结论。

**修复**：

- `eval_evidence.py` 新增 `_current_mapspec_fingerprint`：从 `mapspec_store` 重读当前 MapSpec，并用生产同源 `cartographic_fingerprint` 重算权威当前指纹；读取失败返回空指纹并 fail-closed。
- 只信任 harness 重读写入的 `cartography.mapspec_fingerprint`；`reported_fingerprint` 仅是 transport evidence，不能证明代次。
- fingerprint 缺失/不匹配时：L2-L4 行、product 行与 `visual/{product_ref}` 都投影为 `not_evaluated + current_generation_evidence` / `stale_visual_rule_evidence`。

**证据**：API stale fingerprint 用例覆盖 L2-L4/product/visual；复审确认 **FIXED**。

### P2-1：proxy contrast pass 前端未披露（已清偿）

**修复**：前端收集 visual checks 中所有含 `_proxy` 的 `metric_kind`，渲染 `visual-proxy-disclosure`；zh/en 文案明确「不是逐文本 WCAG 采样」。用户指南同步说明 proxy 口径。

**证据**：`eval-evidence-panel.test.tsx` proxy 披露用例；j85 mock 契约披露 canvas proxy；复审确认 **FIXED**。

### P2-2：revision 双侧 None 时跳过 staleness 检查（已清偿）

**修复**：见 P1-1。revision proof 现在是强制前提；source/current 任一侧不可证明都为 `not_evaluated`。staleness 检查位于 verdict 分支之前，因此 partial/blocked/failed 的旧代次 fail 也不会被误标为当前代次事实。复审确认 **FIXED**。

### P2-3：satisfied 混有非 fulfilled requirement 是否应拒绝 pass（有意拒绝）

初审建议：satisfied 若混有 `failed`/`not_evaluated` 需求行，不应 pass。

**复核结论：拒绝该修复建议成立**。ADR-0183 `_aggregate` 明确支持 `success_threshold < 1.0`；因此 satisfied 可以合法地不要求所有 required rows fulfilled。且 failed required row 已使全局 verdict 为 failed。若投影强制「所有行 fulfilled」，就是在读侧重算并改写 oracle 阈值语义，违反本波「只投影、不重算」的 D-006 决策。

**保留的 trust-boundary 检查**：satisfied 至少有一个 fulfilled row，且每个 fulfilled row 都必须带 `evidence_ids`；否则 `goal_evidence_missing`。复审确认 **rejected-justified**。

## 额外 correctness 清偿

- **L4 anchor 双端一致**：`satisfied → pass` 除 revision/evidence 外还必须过 L4 anchor；`PiAgentHarness.derive_goal_satisfaction`、`reconcile_goal_verification` 与 eval-evidence 读侧一致降级 `l4_anchor_not_passed`。completion pipeline 从 `_cartographic_review.cartography.passed` 传入 anchor。
- **runtime validate 扫描**：`pi_agent_harness.py` 反向扫描只在 fingerprint 匹配时停止；最新但不匹配的 validate 不再遮蔽较早的当前代次证据。
- ** malformed 证据 fail-closed**：`rules.py` 对 layer rows / label rows / explicit text samples 统计 malformed rows；混合有效+畸形输入不得 pass。control fallback 必须存在 `overflow` 序列；仅 `collisions` 不能证明 overflow 为零。
- **cap unknown 前端口径**：无当前代次总分证据时看板显示 cap 状态未知，不再把缺失分数说成「80% cap 已保持」。
- **L5 原始报告唯一权威**：eval-evidence 不再用 `goal_verification.l5_goal_satisfaction` 这个二手投影替代缺失的原始 ADR-0183 report；report 缺席恒为 `goal_satisfaction_absent/not_evaluated`，避免二手 pass 绕过 row-level evidence 证明。

## 低严重度残余（非 P0/P1）

- `runtime_validator.py` 的 heuristic `visual_evidence` 信封仍以诊断用途装载评分字段；该 source 不被 `select_visual_review_summary` 当作权威视觉评审，不影响裁决。保留为命名/口径债。
- `visual_slice_evaluated=true` 与 `normalization_cap_lifted=false` 可出现在无 `runtime_eval_scores` 的旧持久化 review 上；前端现在对无总分证据显示 unknown，但 API 布尔字段本身仍保持既有 bool schema。
- reference layer 仍以 id/type/role 启发式识别；`base_*` 数据层存在误判可能。
- `_component_enabled` 采用 `is not False` 口径，`enabled: 0` 仍视为 enabled。
- j85 是 mock 契约回放；截图写入 `docs/assets/adr-0350-eval-evidence-board.png`。
- SVG `<title>/<desc>` 使用固定 id，多实例同时挂载时会重复。
- legacy `total_score_100_max` 名称保留为兼容 alias，新消费者应读 `total_score`/`total_score_max`。
- `tests/evaluation/recovery_corpus.py` 直接调用 `reconcile_goal_verification` 但未传 revision；其 additive `l5_goal_satisfaction` 因此保持 unproven `not_evaluated`。该 corpus 只断言 overall/contradictions，不影响本波裁决链路。

## 复审

- Reviewer：同一独立 reviewer `bf3868e0` 复审当前最终工作区。
- 结论：P1-1/P1-2 **FIXED**；P2-1/P2-2 **FIXED**；P2-3 **rejected-justified**；runtime scan、L4 anchor、malformed fail-closed **FIXED**；**未发现新 P0/P1，可放行**。

## 最终增量复核

- `text_samples` 非 Sequence/全畸形输入与 layer rows 畸形输入均已 fail-closed；stored L5 projection fallback 已移除，原始 ADR-0183 report 是 L5 唯一权威。
- 同一独立 reviewer 对上述最终增量逐项复核：与 ADR-0183 oracle 语义一致、与正常 MapSpec 形状兼容、**未发现新 P0/P1**。
