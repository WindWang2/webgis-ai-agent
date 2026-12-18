# ADR-0350：评估闭环——规则型视觉评审切片、L5 目标满足度运行时裁决与评估证据看板

**Date:** 2026-12-17/18
**Status:** 已实现
**Branch:** `zcode/p5-eval-loop-visual-rules-goal-satisfaction-20261217-b828b3f9`
**Baselines:** ADR-0063（CartographicQuality 生产门）· ADR-0064（L5 不继承 L4/success_levels 不作生产 review）· ADR-0158（模型视觉评审）· ADR-0183（目标满足度评估器）· origin/master `b828b3f9`

## Context

12-17 基线上有两处长期「未评估」挂账：

1. 视觉反馈轴只消费 `source="visual_judge"` 的模型评审；默认未配置模型时
   `no_visual_judgement` / `visual_judge_disabled` 永远 fail-closed。评估套件
   的 20 分视觉切片名义上延期到 `webgis-visual-judge`，但实现却用 canvas /
   layout heuristic proxies 凑出 `total_score_100_max`，口径错位。
2. ADR-0183 的 `evaluate_goal_satisfaction` 已在 completion pipeline 持久化
   五态报告，却没有接入 PiAgentHarness 的三态 L5；`_success_levels` 只能由
   模型视觉摘要推导，长期 `not_evaluated`。
3. 评估事实分散在 SessionPlan、`_cartographic_review` 与 runtime report 中，
   用户无法看见哪一级通过、哪一级未评估以及缺什么证据。

## Decision

### 1. 规则型视觉评审是确定性证据切片，不是模型评审

新增 `app/lib/harness/visual_evaluator/rules.py`。输入只取已产生的结构化
事实（MapSpec、runtime validate 当前代次报告、可选显式 label/text/reference
证据），不做外部调用、不做像素级审美判断、不做 mutation。每条证据固定
`source="rule_visual_judge"`、`mode="record_only"`，不得冒充
`source="visual_judge"` 的模型评审。

五项检查与阈值：

| check | pass 条件 | 无法判定 |
|---|---|---|
| `legend_presence` | 有非参考数据层且至少 1 个 enabled legend | layers/components/data-layer 证据缺席 |
| `scale_north_presence` | enabled `scale_bar` 与 `north_arrow` 同时在场 | components 证据缺席 |
| `labels_within_frame` | 显式归一化 label boxes 全在 `[0,1]×[0,1]`；无显式 boxes 时 runtime control overflow 数为 0 | 两类证据都缺席 |
| `text_contrast` | 显式文本/底色样本 WCAG ratio ≥ **4.5:1**；无样本时 canvas luminance stddev proxy ≥ **8.0** 且披露 proxy 口径 | 文本与 canvas 证据都缺席 |
| `layer_reference_coverage` | 底到顶顺序中所有数据层都在所有参考层之上（`max(reference_index) < min(data_index)`） | layer 证据缺席 |

切片只有在五项全部 determinate（pass/fail）时才是 `evaluated`；任一
`not_evaluated` 都使整片保持 `not_evaluated` 并列出 missing。 evaluated 时
`score_20_max = 20 * passed_checks / 5`，失败项以 deterministic error critique
进入反馈；未 evaluated 时视觉分贡献为 0。

### 2. 视觉投影优先级与 80% 上限

同代次中模型视觉评审 evaluated 时仍为视觉轴主证据（ADR-0158 零漂移）；
模型缺席/未评估而规则切片 evaluated 时，规则证据是 deterministic fallback。
两者都缺席时视觉轴保持 `not_evaluated`。`select_visual_review_summary` 是
唯一选择口径，append 顺序不再暗含优先级。

`compute_eval_scores` 的 canvas/layout heuristics 只保留为
`heuristic_visual_proxies` 诊断，不再能凑出 100 分口径。总分上限只有在
当前代次规则视觉切片实际 evaluated 后解除：

- 未解除：`total_score_max = 80`、`visual_slice_evaluated=false`、
  `normalization_cap_lifted=false`；
- 已解除：`total_score_max = 100`、视觉分按规则切片通过比例计入，
  `visual_slice_evaluated=true`、`normalization_cap_lifted=true`。

legacy alias `total_score_100_max` 只为兼容保留；新消费者读
`total_score` / `total_score_max` / 两个布尔事实。

### 3. L5 消费持久化目标满足度报告，而不是新 oracle

ADR-0183 的 `evaluate_goal_satisfaction` 仍是唯一目标 oracle。新增纯投影
`project_goal_satisfaction_l5` 把持久化五态报告映射到 harness L5 三态：

| ADR-0183 verdict | harness L5 | 说明 |
|---|---|---|
| `satisfied` | `pass` | 仅当 fulfilled 需求存在、每个 fulfilled 行都有 evidence_ids 且 L4 anchor 已通过 |
| `partial` / `blocked` / `failed` | `fail` | 用户目标未满足，facets/missing 保留 |
| `not_evaluated` / malformed / evidence insufficient | `not_evaluated` | 缺失项逐项披露 |
| revision 不匹配或不可证明 | `not_evaluated` | stale 证据永不认证当前代次 |

`PiAgentHarness` 通过构造器注入的只读 `goal_satisfaction_reader` 消费
SessionPlan `gis_chapter.map_product` 中的报告与 `checked_revision`；reader
缺席或失败只记日志并保持诚实缺席。L1–L4 语义不变；L5 仍不得继承 L4 pass，
`success_levels` 仍不是生产 review 持久化面（ADR-0064 的这一约束不变）。
当目标报告缺席时，ADR-0158 的模型视觉 fallback 语义保持。

### 4. 评估证据只读 API 与看板

新增两个 owner-guarded `session:read` 端点：

- `GET /api/v1/sessions/{session_id}/eval-evidence`：L1–L5 证据阶梯、
  有界回合执行摘要、当前产品 cap/score 状态；可选 `turn_id` 只把 L1 解释为
  回合级，L2–L5 无逐回合快照时显式 `turn_scoped_*_evidence` 缺席。
- `GET /api/v1/sessions/{session_id}/eval-evidence/visual/{product_ref}`：
  当前产品指纹的规则视觉逐项检查、metric/threshold/missing 与 cap 状态。

两端点都带 auth-enforcing Depends、`response_model` 与 scope 标注；API 只做
有界只读投影，不重算 oracle、不写状态。读侧会重读当前 MapSpec 指纹与
mutation revision 做新鲜度证明：跨代次 review/goal 证据只降级为
`not_evaluated` + missing，绝不认证当前代次。L5 只以原始
`map_product.goal_satisfaction` 报告为权威；`goal_verification.l5_goal_satisfaction`
是下游披露投影，绝不能替代原始报告来证明 pass。前端 `EvalEvidencePanel` 在会话面板
默认折叠，用户显式打开后读取证据；阶梯和原生 SVG 逐项结果键盘可达，zh/en
键集一致。缺失证据渲染为 `not_evaluated + missing`，永不默认通过。

## Consequences

- ADR-0064 被**窄化 supersede**：不再有「无 goal oracle 所以 L5 恒未评估」
  的事实；但「L5 不继承 L4、success_levels 不持久化为生产 review」仍是
  约束。目标报告缺失/过期时 L5 仍是 `not_evaluated`。
- 80% 上限不再由模型能力是否上线决定，而由当前代次是否有完整确定性规则
  证据决定。装不出证据时分数保持 80 分上限，绝不用 heuristic 伪造视觉评审。
- 规则切片能提高可复现性，但它不判断美学、风格好坏或语义适切性；模型视觉
  评审和 ADR-0183 目标语义证据仍各有边界。
- OpenAPI/scope 派生面需按仓库流程刷新；本决策不新增 mutating public route。

## Verification（要点）

- `tests/unit/test_visual_rule_evaluator.py`：28 个用例，五项检查均覆盖
  pass/fail/not_evaluated 三态与阈值边界。
- `tests/unit/test_visual_rule_projection.py`：14 个用例，覆盖模型优先、
  规则 fallback、fail-closed、80% cap 只在 evaluated 后解除及分数样例。
- `tests/unit/test_goal_satisfaction_l5.py` + `test_goal_verification_l5_projection.py`：
  25 个用例，覆盖五态映射、revision stale、缺失项、L1–L4 不变。
- `tests/unit/test_eval_evidence_api.py`：16 个用例，覆盖 response shape、
  owner guard/scope 声明、turn 口径、视觉逐项与 fail-closed。
- 前端 `eval-evidence-panel.test.tsx`：13 个 vitest 用例；Playwright
  `j85-eval-evidence-board` mock 旅程通过；i18n key-completeness 通过。
