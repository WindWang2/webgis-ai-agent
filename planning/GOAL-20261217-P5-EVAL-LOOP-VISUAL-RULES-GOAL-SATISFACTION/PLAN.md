# PLAN — P5 评估闭环

## 总体设计（深模块）

1. **RuleVisualEvaluator（WP2）**：一个纯函数模块 `app/lib/harness/visual_evaluator/rules.py`，小接口输入 rendered product facts（mapspec + runtime report + 可选 labels/text samples），输出结构化 `RuleVisualEvaluation`。内部隐藏五项检查、阈值、三态判定、summary 投影。无 IO、无时钟、无外部模型。
2. **投影接入（WP3）**：规则证据以 `source="rule_visual_judge"` 进入 `cartography.visual_evidence`；视觉反馈轴消费 visual/rule 两类证据但显式区分来源。缺失证据继续 fail-closed。`compute_eval_scores` 只在规则切片实际 evaluated 时把 20 分视觉切片计入并声明 `normalization_cap_lifted=true`；否则保持 80% 归一与 heuristic 代理的披露边界。
3. **L5 接入（WP4）**：保持 L1–L4 原逻辑不变；L5 优先读取同一产品/回合已持久化的 ADR-0183 `goal_satisfaction` 报告并映射到 harness 三态。无报告或证据不足继续 `not_evaluated` 且列出 missing。visual error 只能降级，不能单独背书。
4. **只读证据 API（WP5）**：从 SessionPlan/map_product/runtime report 派生证据阶梯与规则视觉结果，零第二事实源；endpoint 使用 `require_owned_session` + `require_scope("session:read", allow_anonymous_owner=True)`，`response_model` typed。
5. **前端看板（WP6）**：`frontend/components/eval/**` 纯展示组件 + API client；原生 SVG 阶梯，键盘可达；无新依赖。
6. **测试纪律**：先写失败测试，再实现。后端测试拆规则、投影、归一、L5、API/fail-closed 多文件；前端 vitest 测渲染/键控/API 映射。

## 工作包顺序

- WP1：本 audit + 基线复测（ruff python_exec 事实）。
- WP2：package migration + rules.py + 三态测试。
- WP3：feedback/verdict/runtime scoring 接入 + fail-closed/normalization tests。
- WP4：derive_goal_satisfaction 可选 goal_report 输入 + PiAgentHarness wiring + tests。
- WP5：schema/service/routes + auth/scope/openapi matrix refresh。
- WP6：frontend API/types/components/i18n。
- WP7：j85 + backend/frontend coverage。
- WP8：ADR-0350/docs/CONTEXT/UBL + final verification/review/PR。

## 关键决策候选（待 DECISIONS 确认）

- `partial/blocked` → harness L5 三态如何映射：初步按 `fail`（目标未满足不是 pass）；但若缺失证据导致 not_evaluated 则保持 not_evaluated。视觉 error 可降级 pass。
- visual/rule 证据选择优先级：模型视觉评审与规则评审并存时，不互相覆盖；反馈轴聚合展示来源明细，L5 目标满足度优先 ADR-0183 报告，visual 只作降级证据。
- `layer_reference_coverage` 的语义：reference/base 层必须在数据层之下；无 reference 声明时若图层证据完整则视为 vacuous pass，缺图层证据才 not_evaluated。

## 节流预算

- 中间只跑单文件/定向 pytest 与 vitest。
- 全量 frontend lint/typecheck/test:ci/build 各一次收尾。
- backend 新 pytest 子集关键阶段跑，最终连续两遍。
- 不等 CI、不 watch。
