"""无进展 / 重复调用检测 V2（ADR-0237 Wave 6, §29）。

现状：legacy 引擎有连败计数（is_suspicious_result 过滤 + 阈值 3）+ 去重
哨兵（(normalize_tool_name(tool), 原始 args 串)）。两个盲区：

1. **别名振荡**：LLM 第 1 轮调 ``buffer``、第 2 轮调 ``buffer_layer`` ——
   名字不同 → 去重哨兵不拦；canonical 名相同 → 实为同一调用。
2. **同参重复失败**：去重哨兵只拦**同进程同轮**的重复；跨轮/失败后的
   同参重试没有模式级判定（连败计数只看结果不看形态）。

本模块提供确定性模式判定（纯函数 + 有界 tracker）：

- ``canonical_call_signature(name, args)``：canonical 工具名（别名折叠）+
  canonical JSON 参数（完整内容增量哈希，不保留大载荷副本）—— 同一语义调用必得同一签名，且与 replay/trace 词汇一致；
- ``CallPatternTracker.record(...)``：返回 reason codes
 （exact_repeat_failure / alias_oscillation / repeated_read / repeated_mutation），
  上游真实状态变化时防误报（状态代数由调用方传入 ``state_epoch``）。

与既有机制的关系：**additive** —— 连败阈值语义不动；tracker 只补充形态
级 reason codes 供引擎失败详情与 trace 使用。
"""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: Default consecutive-no-progress threshold (settings/env can override).
_DEFAULT_NO_PROGRESS_THRESHOLD = 3

#: Bounded per-session tracker registry (ARCH-18 single owner).
_SESSION_TRACKER_MAX = 64
_session_progress_trackers: "OrderedDict[str, GisProgressTracker]" = OrderedDict()


def no_progress_threshold() -> int:
    """Resolve the consecutive-no-progress threshold (settings + env override).

    ARCH-18: single resolution point shared by the Pi hard-stop adapter, the
    legacy engine's stream/non-stream circuits, and ``GisProgressTracker``.
    """
    try:
        from app.core.config import settings as _s

        default = int(getattr(_s, "LLM_NO_PROGRESS_THRESHOLD", _DEFAULT_NO_PROGRESS_THRESHOLD))
    except Exception:  # noqa: BLE001
        default = _DEFAULT_NO_PROGRESS_THRESHOLD
    import os

    try:
        thr = int(os.getenv("LLM_NO_PROGRESS_THRESHOLD", str(default)))
    except (TypeError, ValueError):
        thr = default
    return max(1, thr)


def next_no_progress_streak(streak: int, *, has_progress: bool) -> int:
    """Single counting rule for every host: progress resets, else +1."""
    return 0 if has_progress else max(0, int(streak)) + 1


def no_progress_should_stop(streak: int, threshold: Optional[int] = None) -> bool:
    """True when a consecutive no-progress streak reached the threshold."""
    limit = int(threshold) if threshold else no_progress_threshold()
    return int(streak) >= max(1, limit)


def get_session_progress_tracker(session_id: str) -> "GisProgressTracker":
    """Bounded LRU of per-session trackers, shared by both Agent hosts.

    Before ARCH-18 the Pi bridge kept its own ``_gis_progress_trackers`` while
    ``pi_no_progress`` kept a parallel streak dict — two ledgers for the same
    session observing different state. Both now resolve THIS tracker.
    """
    if not session_id:
        return GisProgressTracker()
    tracker = _session_progress_trackers.pop(session_id, None)
    if tracker is None:
        if len(_session_progress_trackers) >= _SESSION_TRACKER_MAX:
            _session_progress_trackers.popitem(last=False)
        tracker = GisProgressTracker()
    _session_progress_trackers[session_id] = tracker
    return tracker


def clear_session_progress_tracker(session_id: str) -> None:
    _session_progress_trackers.pop(session_id, None)


def canonical_call_signature(tool_name: str, arguments: Any) -> str:
    """稳定调用签名：canonical 名 + canonical 化参数（§29）。

    - 工具名经别名折叠（registry._TOOL_NAME_ALIASES 同源）；
    - 参数键排序、完整载荷增量哈希 —— 100k 要素 GeoJSON 与其 ref 游标版本
      若 ref 相同则签名一致（同一份输入数据）；
    - 输出为 16-hex 摘要 + 可读前缀，跨进程确定。
    """
    from app.tools.argument_normalization import resolve_tool_name

    canonical = resolve_tool_name(tool_name or "")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (json.JSONDecodeError, ValueError):
            arguments = {"__raw__": arguments}
    if not isinstance(arguments, dict):
        arguments = {"__value__": arguments}
    import hashlib

    digest = hashlib.sha256()
    encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    for chunk in encoder.iterencode(arguments):
        digest.update(chunk.encode("utf-8"))
    return f"{canonical}:{digest.hexdigest()[:16]}"



@dataclass
class _CallRecord:
    signature: str
    outcome: str                      # ok | error | timeout | cancelled
    state_epoch: int                  # 调用方声明的上游状态代（SessionPlan revision 等）


@dataclass
class CallPatternTracker:
    """单轮（turn 级）调用模式 tracker。有界、确定性、无内容存储。"""

    max_records: int = 64
    repeated_read_threshold: int = 3
    records: List[_CallRecord] = field(default_factory=list)
    _by_signature: Dict[str, _CallRecord] = field(default_factory=OrderedDict)
    _name_variants: Dict[str, set] = field(default_factory=dict)

    def record(
        self,
        tool_name: str,
        arguments: Any,
        outcome: str,
        *,
        state_epoch: int = 0,
        is_read_only: bool = False,
        is_mutation: bool = False,
    ) -> List[str]:
        """记录一次调用，返回触发的原因码（可能为空）。"""
        signature = canonical_call_signature(tool_name, arguments)
        reasons: List[str] = []
        prev = self._by_signature.get(signature)

        if prev is not None:
            if prev.outcome != "ok" and outcome != "ok" and prev.state_epoch == state_epoch:
                reasons.append("exact_repeat_failure")
            if outcome == "ok" and is_read_only and prev.state_epoch == state_epoch:
                # 同签名只读调用 + 状态未变 → 反复读
                count = sum(
                    1 for r in self.records
                    if r.signature == signature and r.state_epoch == state_epoch
                )
                if count + 1 >= self.repeated_read_threshold:
                    reasons.append(f"repeated_read:{count + 1}")
            if outcome == "ok" and is_mutation and prev.state_epoch == state_epoch:
                reasons.append("repeated_mutation_no_state_change")
            # 别名振荡：同一签名以不同原始名调用
            names = self._name_variants.setdefault(signature, set())
            names.add((tool_name or "").strip())
            if len(names) > 1:
                reasons.append("alias_oscillation")

        rec = _CallRecord(signature=signature, outcome=outcome, state_epoch=state_epoch)
        self.records.append(rec)
        self._by_signature[signature] = rec
        self._name_variants.setdefault(signature, set()).add((tool_name or "").strip())
        # 有界（review R1 minor：_name_variants 与 records 同步修剪 ——
        # 此前变体表无界增长，「有界 tracker」名不副实；别名振荡检测只需要
        # 环内最近记录的签名）
        if len(self.records) > self.max_records:
            drop = self.records[: len(self.records) - self.max_records]
            self.records = self.records[len(self.records) - self.max_records:]
            kept_sigs = {r.signature for r in self.records}
            for d in drop:
                if self._by_signature.get(d.signature) is d and d.signature not in kept_sigs:
                    self._by_signature.pop(d.signature, None)
            for sig in list(self._name_variants):
                if sig not in kept_sigs:
                    self._name_variants.pop(sig, None)
        return reasons

    def reason_summary(self) -> str:
        """诊断摘要（引擎失败详情/trace 用，有界）。"""
        if not self.records:
            return ""
        from collections import Counter

        outcomes = Counter(r.outcome for r in self.records)
        return f"calls={len(self.records)} outcomes={dict(outcomes)}"


# ---------------------------------------------------------------------------
# ADR-0103（§九）：GIS-aware 无进展诊断。
#
# 在形态级 reason codes 之上叠加两类**真实状态停滞**观测：
# - unchanged_map:N   连续 N 次成功调用后 mapspec 指纹纹丝不动（地图没变，
#   模型还在反复分析/反复要求展示）；
# - unchanged_workflow:N 连续 N 次成功调用后 SessionPlan capability 进度
#   停滞（工作流没推进）；
# - repeated_planning:N 规划签名重复出现（同样的计划被一再重发）。
# 达到阈值的 reason codes 由调用方用于切换 fallback/repair，而不是继续
# 烧 tokens。tracker 只存代数与签名，不存内容；同输入必同输出。
#
# 停滞窗口按「什么都没动」起算：某一维度在本调用里发生了变化 = 有进展，
# 另一维度的停滞计数随之归零。「地图在变、工作流没动」不是停滞 —— 已上传
# 数据建层 / 调样式的回合里 SessionPlan 能力行要到产品组装才变，按各维
# 独立计数时 unchanged_workflow:N 连报三次就把正在制图的回合硬停了（视觉
# 闭环 QA：Case 10 r18 在 style_inspect → style_apply →
# update_layer_appearance 三连后被中止，产品组装与收口没机会执行；全程
# 76 个 pi_aborted 回合里 67 个带此签名）。两维都原地不动的真打转仍在
# 原阈值处上报（地图维第 4 次、工作流维第 6 次），H03 的硬停保护不变。
# ---------------------------------------------------------------------------

_PLANNING_HISTORY_MAX = 16


@dataclass
class GisProgressTracker:
    """map/workflow 代数停滞 + 规划重复的确定性诊断器。

    ARCH-18: also owns the consecutive-no-progress streak used by the Pi
    hard-stop (and, via the shared helpers, the legacy engine circuits), so
    both hosts read/write ONE per-session state machine.
    """

    map_stale_threshold: int = 4
    workflow_stale_threshold: int = 6
    planning_repeat_threshold: int = 2
    pattern: CallPatternTracker = field(default_factory=CallPatternTracker)
    #: Consecutive no-progress observations; None threshold → env resolver.
    no_progress_streak: int = 0
    no_progress_threshold: Optional[int] = None

    _last_map_epoch: Optional[str] = None
    _map_stale_streak: int = 0
    _last_workflow_epoch: Optional[str] = None
    _workflow_stale_streak: int = 0
    _planning_counts: Dict[str, int] = field(default_factory=OrderedDict)

    def record_no_progress(self, *, has_progress: bool) -> bool:
        """Advance/reset the consecutive streak; True when the host must stop."""
        self.no_progress_streak = next_no_progress_streak(
            self.no_progress_streak, has_progress=has_progress
        )
        return no_progress_should_stop(
            self.no_progress_streak, self.no_progress_threshold
        )

    def record_call(
        self,
        tool_name: str,
        arguments: Any,
        outcome: str,
        *,
        state_epoch: int = 0,
        map_epoch: str = "",
        workflow_epoch: str = "",
        is_read_only: bool = False,
        is_mutation: bool = False,
    ) -> List[str]:
        reasons = list(self.pattern.record(
            tool_name, arguments, outcome,
            state_epoch=state_epoch,
            is_read_only=is_read_only,
            is_mutation=is_mutation,
        ))
        if outcome != "ok":
            # 失败调用不推进停滞计数（失败另有 exact_repeat_failure 管辖）
            return reasons

        # 本次调用是否改变了某一维度（首次观测只建基线，不算变化）。
        map_changed = (
            bool(map_epoch) and self._last_map_epoch is not None
            and map_epoch != self._last_map_epoch
        )
        workflow_changed = (
            bool(workflow_epoch) and self._last_workflow_epoch is not None
            and workflow_epoch != self._last_workflow_epoch
        )
        # 另一维度变了 = 有进展：本维度的停滞窗口重新起算。
        if workflow_changed:
            self._map_stale_streak = 0
        if map_changed:
            self._workflow_stale_streak = 0

        if is_read_only:
            # 只读工具本来就不应改变地图/工作流；状态检查、目录轮询、
            # catalog 读取不构成「试图改图但地图没变」。它们仍参与形态级
            # repeated_read/exact_repeat 判定，并同步最新 epoch 基线（外部
            # chrome/异步导出造成的状态变化应被后续 mutation 正确对比），
            # 但不推进 unchanged_map/workflow 硬停连击。
            if map_epoch:
                self._last_map_epoch = map_epoch
            if workflow_epoch:
                self._last_workflow_epoch = workflow_epoch
            return reasons

        if map_epoch:
            if self._last_map_epoch is None:
                # 首次观测：基线调用计入停滞窗口（窗口内地图始终未变；
                # 真正改图的调用必然带来不同指纹 → 立即清零）。
                self._map_stale_streak = 1
            elif map_epoch == self._last_map_epoch:
                self._map_stale_streak += 1
            else:
                self._map_stale_streak = 0
            if self._map_stale_streak >= self.map_stale_threshold:
                reasons.append(f"unchanged_map:{self._map_stale_streak}")
            self._last_map_epoch = map_epoch

        if workflow_epoch:
            if self._last_workflow_epoch is None:
                self._workflow_stale_streak = 1
            elif workflow_epoch == self._last_workflow_epoch:
                self._workflow_stale_streak += 1
            else:
                self._workflow_stale_streak = 0
            if self._workflow_stale_streak >= self.workflow_stale_threshold:
                reasons.append(f"unchanged_workflow:{self._workflow_stale_streak}")
            self._last_workflow_epoch = workflow_epoch
        return reasons

    def record_planning(self, signature: str) -> List[str]:
        """记录一次规划产出的签名；重复出现达阈值 → repeated_planning:N。"""
        reasons: List[str] = []
        count = self._planning_counts.get(signature, 0) + 1
        self._planning_counts[signature] = count
        # 已存在的 signature 计数更新必须刷新 LRU 位置 —— 否则紧随其后的
        # 淘汰会把刚计数的签名从头部删掉（重复计数丢失）。
        self._planning_counts.move_to_end(signature)
        if len(self._planning_counts) > _PLANNING_HISTORY_MAX:
            # 淘汰最旧（OrderedDict 头部）
            for key in list(self._planning_counts):
                self._planning_counts.pop(key, None)
                if len(self._planning_counts) <= _PLANNING_HISTORY_MAX:
                    break
        if count >= self.planning_repeat_threshold:
            reasons.append(f"repeated_planning:{count}")
        return reasons

    def diagnose(self) -> str:
        """一次性诊断摘要（fallback/repair 决策与 trace 用；有界）。"""
        parts = [self.pattern.reason_summary()]
        if self._map_stale_streak:
            parts.append(f"map_stale={self._map_stale_streak}")
        if self._workflow_stale_streak:
            parts.append(f"workflow_stale={self._workflow_stale_streak}")
        return "; ".join(p for p in parts if p)
