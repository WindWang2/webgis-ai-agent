"""Pi 原生组合执行 harness（GOAL-20261201-01，WP02–WP07）。

单一事实源不变：ToolRegistry（执行真相）、ToolDispatchService（闸序）、
turn_journal（事件账本）、dispatch cache（结果 rendezvous）。本包只是宿主侧
**加性**层：

- :mod:`eligibility` —— descriptor → 组合资格封闭分类（WP02）；
- :mod:`tracker` —— per-turn 父子树（vendor 嵌套 id 约定）+ 预算收紧层（WP03/04）；
- :mod:`receipts` —— journal detail / resultAbi.composition / task_complete
  summary 的有界加性投影（WP06）。

组合执行本身仍由 vendor codemode（ctx.executeTool/QuickJS）承载 —— 宿主
不自造调度器（红线）；嵌套副作用工具默认 typed 拒绝（WP05，DECISIONS D5）。
"""
from app.services.chat.pi_composition.eligibility import (
    COMPOSITION_CLASSES,
    CompositionEligibility,
    classify_tool,
)
from app.services.chat.pi_composition.receipts import (
    attach_composition_to_response,
    composition_detail,
)
from app.services.chat.pi_composition.tracker import (
    Admission,
    CompositionBudget,
    CompositionTracker,
    parse_parent_id,
    peek_tracker,
    pop_tracker,
    tracker_for,
)

__all__ = [
    "COMPOSITION_CLASSES",
    "CompositionBudget",
    "CompositionEligibility",
    "CompositionTracker",
    "Admission",
    "attach_composition_to_response",
    "classify_tool",
    "composition_detail",
    "parse_parent_id",
    "peek_tracker",
    "pop_tracker",
    "tracker_for",
]
