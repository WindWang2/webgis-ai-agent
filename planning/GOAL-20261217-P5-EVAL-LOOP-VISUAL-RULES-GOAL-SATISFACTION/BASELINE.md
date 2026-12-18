# BASELINE — P5 评估闭环（2026-12-17）

基线：`origin/master` = `b828b3f90`（2026-12-16）。本文件先承载 WP1 审计结果；后续轮次只追加校准，不改写历史事实。

## 1. 开局事实

- worktree：`/home/kevin/projects/webgis/wt-20261217-p5`
- branch：`zcode/p5-eval-loop-visual-rules-goal-satisfaction-20261217-b828b3f9`
- master 在创建 worktree 时未前移；open PR：#2464（P6）、#2463（P1）、#2462（qa open api scenes）。
- Python venv 与 frontend pnpm 依赖已安装成功。
- 预先记录的 ruff 风险：`tests/unit/python_exec/test_runs_orchestration.py:314` 在干净 master 上有既有 `DTZ001`；P5 验收命令含 `ruff check app/ tests/ main.py manage.py`，需要尽早复测并做边界内决策。

## 2. 评估证据数据流图（现状）

```text
[生产者: runtime_validator.validate_runtime]
  headless report.json / map.png / controls / canvas / probeResults
  + compute_eval_scores(report, mapspec)
      ├─ total_score_80_max = 25+20+15+10+10（确定性五项）
      └─ 20 分“视觉质量”段当前由 heuristic proxies 凑出：
         luminanceStdDev/dominantRatio/transparentRatio/overflow/collisions
         status 固定标为 heuristic_visual_proxies，不是视觉评审
  └─ tool result.visual_evidence
       source="headless_canvas_and_layout_proxies"（披露型，当前无消费者）
       │
       ▼
[生产者/接线: PiAgentHarness.evaluate_with_evidence]
  _collect_cartographic_evidence()
    ├─ 重读 session-owned state，重算 deterministic desired/runtime review
    ├─ fingerprint 匹配时把 runtime visual_evidence 附加到 cartography.visual_evidence
    └─ 产出 CartographicReviewEvidence（checks/visual_evidence/status）
       │
       ▼
  attach_visual_judgement(session_id, cartography, results_by_id)
    ├─ injected CARTO_VISUAL_JUDGE / critic runtime v2 / legacy VLM
    ├─ 默认未配置 → VisualJudgeReport(status=not_evaluated,
    │              reason=visual_judge_disabled, source=visual_judge)
    ├─ append summary 到 cartography.visual_evidence
    └─ append VISUAL_ORACLE / VISUAL_<dimension> checks（record-only）
       │
       ▼
[消费者 1: cartography_feedback._axis_from_visual_evidence]
  只消费 source == "visual_judge" 的最后一条摘要
    ├─ evaluated → visual axis score/pass/fail
    └─ absent/not evaluated → not_evaluated(reason=no_visual_judgement 或原 reason)
       │
       ▼
  attach_unified_feedback → cartography.feedback + verdict_summary 注入
       │
       ▼
[消费者 2: visual_evaluator.derive_goal_satisfaction]
  只消费 source == "visual_judge" 的最后一条摘要
    ├─ 无 evaluated visual summary → L5 not_evaluated
    ├─ L4 anchor 未通过 → L5 not_evaluated/l4_anchor_not_passed
    ├─ error critiques → L5 fail
    └─ 否则 → L5 pass
       │
       ▼
  PiAgentHarness._success_levels → success_levels.goal_satisfaction（L5）
  注意：success_levels 是评估返回的 observability projection，不作为生产 review 持久化。

[生产者/接线: GIS completion pipeline]
  evaluate_goal_satisfaction(chapter, map_product, cartographic_review, receipts)
    ├─ ADR-0183 GoalSatisfactionReport（satisfied/partial/blocked/failed/not_evaluated）
    ├─ deterministic/structural 证据才能支撑 fulfilled；visual/assisted 只能降级/注释
    └─ 写入 map_product["goal_satisfaction"] + 可选 goal_repair_plan
       │
       ▼
  reconcile_goal_verification(goal_report, observation_health, chapter, ...)
    ├─ 生成 map_product["goal_verification"]（一致性槽位）
    ├─ quality_review_present=False → scientific_quality=not_evaluated
    └─ 注释处把 L4/L5 未评估列为诚实缺口
       │
       ▼
[消费者: SSE/session_plan/goal_repair/分析面]
  只读 map_product 上的 goal_satisfaction / goal_verification。
```

## 3. 当前未评估/挂账位置

1. **视觉评审切片**：`source="visual_judge"` 的生产者存在，但默认 `visual_judge_disabled`，所以没有模型评审时视觉轴是 `not_evaluated(reason=no_visual_judgement/visual_judge_disabled)`。
2. **80% 归一上限**：规格与 CONTEXT 仍写“视觉评审切片 20% 延期，分数归一到 80% max”。实现上 `compute_eval_scores` 已有一个 `total_score_100_max`，但 20 分来自 `heuristic_visual_proxies`，并非评审切片；summary 仍以 `/80.0` 表述。这里是要修正的口径错位。
3. **L5**：`PiAgentHarness._success_levels` 的 L5 只由 visual-judge 摘要推导，默认长期 `not_evaluated`；ADR-0183 的 `evaluate_goal_satisfaction` 已接入 completion pipeline，但没有接入 harness L5 runtime adjudication。
4. **reconcile 注释**：`goal_verification/reconcile.py` 在 quality review absent 时将 scientific quality 置为 `not_evaluated`，注释明确 L4/L5 未评估；这不是 L5 目标满足度评估器本身。

## 4. 关键命名冲突（必须在设计中显式区分）

- harness L5 键名：`goal_satisfaction`，三态 `pass/fail/not_evaluated`。
- ADR-0183 服务：`GoalSatisfactionReport`，五态 `satisfied/partial/blocked/failed/not_evaluated` + harness signal。
- 二者共享名字但不是同一词表。本波只做显式映射与证据来源披露，不把五态报告冒充三态视觉裁决。

## 5. 已确认接缝与约束

- `app/lib/harness/visual_evaluator.py` 是既有模块文件；任务要求新增 `app/lib/harness/visual_evaluator/rules.py`。Python 不允许同名 module/package 同时可被正常导入，需要把既有模块迁移为 package（`visual_evaluator/__init__.py` 保持原公开面），再新增 `rules.py`。该迁移属于视觉评审面。
- 现有消费者都精确过滤 `source == "visual_judge"`；新增 `rule_visual_judge` 必须显式 widening，否则只会落账不被消费。
- 消费者取序不一致：L5/feedback 取最后一条 visual judge 摘要，verdict_summary 取第一条。规则证据接入时必须定义确定性优先级，不能让 append 顺序成为隐式语义。
- `visual_evidence` 序列化最多保留 4 条；新增生产者不能挤掉关键证据而不披露。
- rule-based visual evidence 不得冒充模型评审：`source` 固定 `rule_visual_judge`，`evidence_class` 可用 deterministic/structural 级别表达，但不得在 evidence grading 中单独支撑 ADR-0183 fulfilled（沿用 visual/assisted 不背书原则）。

## 6. 初始验证基线

- `pnpm install --frozen-lockfile`：exit 0。
- `pip install -r requirements-dev.txt -c requirements.lock`：exit 0。
- 尚未跑 ruff/测试；第一轮实现前先跑定向基线。
