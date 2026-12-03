"""组合执行 tracker（GOAL-20261201-01 WP03/WP04）。

per-turn 进程内派生态：父子关系来自 vendor 嵌套 id 约定
``<parentToolCallId>/<n>``（vendor/pi nested-tool-calls.ts:187-192）+ 回调入口
（agent_pi_bridge.dispatch_tool）的注册时机 —— **不从模型叙述猜测父子**。

不是第二账本：tracker 只活在一个 turn 的进程内（随 ``_cleanup_turn_state``
清理）；持久重建路径是既有 turn_journal 事件的 composition detail（receipts/
桥接注入），本模块不落盘。

预算（DECISIONS D6）：全部是既有硬帽之内的**收紧层** —— env 可再收紧，
超过硬上限的 env 值被夹回硬上限（绝不放宽）。超限 = 拒绝**新**子调用
（typed reason），不打断已运行分支；收尾 ``summary(incomplete=True, reason)``。

语义区分（诚实披露）：
- ``incomplete``：组合未能跑完（仍有 running 节点 / 预算拒绝过新调用）；
- ``nested_failed`` / ``nested_cancelled``：部分子步骤失败/取消 —— 与
  incomplete 独立计数，脚本可自行 catch 继续（vendor codemode 语义），
  宿主不替它判定整体成败。
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

from app.services.chat.pi_composition.eligibility import (
    CompositionEligibility,
    classify_tool,
)

logger = logging.getLogger(__name__)

#: vendor 嵌套 id 约定：``<parent>/<n>``（n 为十进制 scope 序号）。顶层模型
#: 调用 id（provider 形如 call_…/toolu_…）不含该结构 —— 正则不命中 = 顶层。
_NESTED_ID_RE = re.compile(r"^(.+)/(\d+)$")

#: typed 拒绝/状态词表（封闭；测试与文档钉住）。
REJECT_DEPTH = "COMPOSITION_DEPTH_EXCEEDED"
REJECT_CHILDREN = "COMPOSITION_CHILDREN_EXCEEDED"
REJECT_OUTPUT = "COMPOSITION_OUTPUT_BUDGET_EXCEEDED"
REJECT_WALL = "COMPOSITION_WALL_BUDGET_EXCEEDED"
REJECT_MUTATING_NESTED = "MUTATING_NESTED_REJECTED"
#: nested blocked（未知/tier-3/不可用）≠ mutating —— 拒绝文案与原因分离
#: （R1 P3-5：不得把 blocked 谎报成「会改状态」）。
REJECT_NESTED_BLOCKED = "NESTED_TOOL_BLOCKED"
REJECT_NODE_CAP = "COMPOSITION_NODE_CAP_EXCEEDED"

STATUS_RUNNING = "running"
STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

#: tracker 注册表上限（与会话 LRU 同量级；泄漏面有界）。
_MAX_TRACKERS = 128
#: 单 tracker 节点上限（防御：即使预算被 env 调整也不失控）。
_MAX_NODES = 512


# ---------------------------------------------------------------------------
# 预算（D6：默认=收紧层；env 只能收紧，超过硬上限被夹回）。
# ---------------------------------------------------------------------------

_HARD_MAX_DEPTH = 8
_HARD_MAX_CHILDREN = 128          # ≤ vendor NESTED_CALL_LIMITS.maxCalls=256
_HARD_MAX_OUTPUT_BYTES = 1024 * 1024
_HARD_MAX_WALL_S = 300            # ≤ PI_TURN_TOTAL_TIMEOUT 默认

_DEFAULT_MAX_DEPTH = 3
_DEFAULT_MAX_CHILDREN = 32
_DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024
_DEFAULT_MAX_WALL_S = 240

_ENV_DEPTH = "PI_COMPOSITION_MAX_DEPTH"
_ENV_CHILDREN = "PI_COMPOSITION_MAX_CHILDREN"
_ENV_OUTPUT = "PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES"
_ENV_WALL = "PI_COMPOSITION_MAX_WALL_S"


def _env_int(name: str, default: int, hard_cap: int) -> int:
    """env 收紧读取：≤0 → 硬上限（组合预算不可用 env 关闭/绕过）；
    超过硬上限 → 夹回。"""
    try:
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            return default
        value = int(raw)
    except ValueError:
        return default
    if value <= 0:
        return hard_cap
    return min(value, hard_cap)


@dataclass(frozen=True)
class CompositionBudget:
    max_depth: int
    max_children: int
    max_output_bytes: int
    max_wall_s: int

    @classmethod
    def from_env(cls) -> "CompositionBudget":
        return cls(
            max_depth=_env_int(_ENV_DEPTH, _DEFAULT_MAX_DEPTH, _HARD_MAX_DEPTH),
            max_children=_env_int(_ENV_CHILDREN, _DEFAULT_MAX_CHILDREN, _HARD_MAX_CHILDREN),
            max_output_bytes=_env_int(_ENV_OUTPUT, _DEFAULT_MAX_OUTPUT_BYTES, _HARD_MAX_OUTPUT_BYTES),
            max_wall_s=_env_int(_ENV_WALL, _DEFAULT_MAX_WALL_S, _HARD_MAX_WALL_S),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "max_depth": self.max_depth,
            "max_children": self.max_children,
            "max_output_bytes": self.max_output_bytes,
            "max_wall_s": self.max_wall_s,
        }


# ---------------------------------------------------------------------------
# 节点与 admission。
# ---------------------------------------------------------------------------

@dataclass
class CompositionNode:
    call_id: str
    name: str
    parent_id: Optional[str]
    depth: int                      # 0 = 顶层模型调用
    eligibility: CompositionEligibility
    started_monotonic: float
    status: str = STATUS_RUNNING
    error_code: str = ""
    output_bytes: int = 0
    duration_ms: Optional[int] = None
    #: True = 仅由子调用 id 反推的父占位（vendor 内置工具如 codemode 不回调
    #: 宿主，只能从事件流补注册；占位仅用于树/预算，不伪造工具身份）。
    provisional: bool = False


@dataclass(frozen=True)
class Admission:
    allowed: bool
    reason_code: str = ""
    parent_id: Optional[str] = None
    depth: int = 0
    #: 资格层 typed 原因（blocked 时透出；封闭词表见 eligibility）。
    reasons: tuple[str, ...] = ()


def _node_key(call_id: str) -> str:
    """节点/拒绝缓存的统一 key（全量 id）。

    R1 P3-4：provisional 父曾用 ``parent_id[:160]``、普通节点用全量 id ——
    超长 id 会分裂成两个逻辑节点。改为**全量 id 统一作 key**（vendor id 由
    provider/recorder 生成，长度有界；658 字符级的畸形 id 也只有几百字节），
    显示/证据字段仍按 160 截断。截断键不可用：超长父的前 160 字符恰是子 id
    的前缀时会与子键碰撞。
    """
    return str(call_id or "")


def parse_parent_id(call_id: str) -> Optional[str]:
    """vendor 嵌套 id → 父 id；顶层 id → None（正则不命中）。"""
    if not call_id:
        return None
    match = _NESTED_ID_RE.match(call_id)
    return match.group(1) if match else None


class CompositionTracker:
    """单 (session, turn) 的组合调用树 + 预算记账（进程内，无 await）。"""

    def __init__(
        self,
        session_id: str,
        turn_id: str,
        budget: Optional[CompositionBudget] = None,
    ) -> None:
        self.session_id = session_id
        self.turn_id = turn_id
        self.budget = budget or CompositionBudget.from_env()
        self._nodes: dict[str, CompositionNode] = {}
        self._started_monotonic = time.monotonic()
        self._output_bytes = 0
        self._unknown_completions = 0
        self._rejected_count = 0
        self._last_reject_reason = ""
        #: 被拒 id → 首次裁决（双源幂等：事件泵与 HTTP 回调各注册一次同一
        #: 嵌套 id 时只拒绝/计数一次；有界 ≤256）。
        self._rejected_admissions: dict[str, Admission] = {}

    # -- 注册（dispatch 回调入口） ----------------------------------------

    def register_call(
        self, call_id: str, name: str, registry: Any
    ) -> Admission:
        """dispatch/事件双源准入：解析父子 + 资格/预算裁决。

        幂等：同一 call_id 二次注册（事件泵先见 start、HTTP 回调后来；或反之）
        返回既有节点结论，不重复计预算。

        vendor 内置工具（codemode 等）不回调宿主 —— 其顶层调用只从事件泵注册。
        若子调用回调先到（竞态），按 vendor id 约定建 provisional 父占位
        （id 由 vendor 构造，非模型可控；占位只影响树/预算，不伪造工具身份）。
        """
        if not call_id:
            # 空 id（畸形回调）：不建节点、不计数 —— 无身份可追踪。
            return Admission(False, "EMPTY_CALL_ID", None, 0)
        key = _node_key(call_id)
        existing_rejection = self._rejected_admissions.get(key)
        if existing_rejection is not None:
            return existing_rejection
        existing = self._nodes.get(key)
        if existing is not None:
            if existing.provisional and name:
                # 事件泵/回调补全真实身份（深度不变）。
                existing.name = name[:128]
                existing.eligibility = classify_tool(registry, name)
                existing.provisional = False
            return Admission(True, "", existing.parent_id, existing.depth)

        parent_id = parse_parent_id(call_id)
        parent_key = _node_key(parent_id) if parent_id is not None else ""
        if parent_id is not None and parent_key in self._nodes:
            depth = self._nodes[parent_key].depth + 1
        elif parent_id is not None:
            # 父未注册（codemode 等 vendor 内置工具无宿主回调；竞态窗口）：
            # 依 vendor id 约定建 provisional 父（depth = 父 id 的 '/' 数），
            # 子调用真实深度 = 父 depth + 1。id 由 vendor 构造 —— 模型不能
            # 指定 parentToolCallId/嵌套 id 的父段（provider 顶层 id 恰含 '/'
            # 只会导致**更保守**的 nested 判定，方向 fail-closed）。
            parent_depth = parent_id.count("/")
            grand = parse_parent_id(parent_id)
            grand_key = _node_key(grand) if grand is not None else ""
            self._nodes[parent_key] = CompositionNode(
                call_id=parent_key,
                name="",
                parent_id=grand_key if grand_key in self._nodes else None,
                depth=parent_depth,
                eligibility=classify_tool(registry, ""),
                started_monotonic=time.monotonic(),
                provisional=True,
            )
            depth = parent_depth + 1
        else:
            parent_id = None
            depth = 0

        eligibility = classify_tool(registry, name)

        # -- 资格（nested blocked/mutating 拒绝；顶层交给既有闸） -----------
        if depth >= 1 and not eligibility.nested_allowed:
            code = (
                REJECT_MUTATING_NESTED
                if eligibility.cls == "mutating"
                else REJECT_NESTED_BLOCKED
            )
            return self._reject(
                Admission(False, code, parent_id, depth, eligibility.reasons if code == REJECT_NESTED_BLOCKED else ()),
                call_id,
            )

        # -- 预算（只拒新子调用；顶层与已运行分支不受影响） -----------------
        if depth > self.budget.max_depth:
            return self._reject(Admission(False, REJECT_DEPTH, parent_id, depth), call_id)
        if depth >= 1 and self._nested_count() >= self.budget.max_children:
            return self._reject(Admission(False, REJECT_CHILDREN, parent_id, depth), call_id)
        if depth >= 1 and self._output_bytes >= self.budget.max_output_bytes:
            return self._reject(Admission(False, REJECT_OUTPUT, parent_id, depth), call_id)
        if depth >= 1 and (time.monotonic() - self._started_monotonic) > self.budget.max_wall_s:
            return self._reject(Admission(False, REJECT_WALL, parent_id, depth), call_id)

        # R2 P3-3：节点帽处理放在其余预算闸**之后** —— 只因节点多而逐出历史
        # 不会为注定被拒的调用白白churn。顶层调用先尝试逐出最老终态节点
        # （无 await 的单循环内安全），绝不让顶层因组合历史被拒。
        if len(self._nodes) >= _MAX_NODES:
            if not self._evict_oldest_terminal():
                if depth >= 1:
                    return self._reject(Admission(False, REJECT_NODE_CAP, parent_id, depth), call_id)

        self._nodes[key] = CompositionNode(
            call_id=key,
            name=name[:128],
            parent_id=parent_id,
            depth=depth,
            eligibility=eligibility,
            started_monotonic=time.monotonic(),
        )
        return Admission(True, "", parent_id, depth)

    # -- 完成（dispatch 返回/取消/异常） ----------------------------------

    def complete_call(
        self,
        call_id: str,
        *,
        ok: bool = True,
        output_bytes: int = 0,
        cancelled: bool = False,
        error_code: str = "",
    ) -> None:
        node = self._nodes.get(_node_key(call_id))
        if node is None:
            if _node_key(call_id) in self._rejected_admissions:
                # admission 已拒绝的调用：其 vendor end 事件不是「未知完成」，
                # 已在 nested_rejected 计数 —— 不重复记 unknown。
                return
            # 无 start 的 end（C17 abort 批尾）/迟到回执：诚实计数，不伪造节点。
            self._unknown_completions += 1
            return
        if node.status != STATUS_RUNNING:
            return  # 幂等：重复 end 不覆盖终态
        node.duration_ms = int((time.monotonic() - node.started_monotonic) * 1000)
        node.output_bytes = max(0, min(int(output_bytes or 0), self.budget.max_output_bytes))
        # 聚合输出预算只计**嵌套**子调用（组合的内部结果面）；顶层调用由
        # 既有 turn 预算治理，不因组合历史被拒。
        if node.depth >= 1:
            self._output_bytes += node.output_bytes
        if cancelled:
            node.status = STATUS_CANCELLED
        elif ok:
            node.status = STATUS_OK
        else:
            node.status = STATUS_FAILED
            node.error_code = str(error_code or "")[:64]

    def mark_cancelled_pending(self) -> None:
        """turn 终止（abort/settle）时把仍 running 的节点标 cancelled。"""
        for node in self._nodes.values():
            if node.status == STATUS_RUNNING:
                node.status = STATUS_CANCELLED
                node.duration_ms = int((time.monotonic() - node.started_monotonic) * 1000)

    # -- 投影 --------------------------------------------------------------

    def envelope_for(self, call_id: str) -> dict[str, Any]:
        """单调用组合证据（resultAbi.composition；有界）。"""
        key = _node_key(call_id)
        node = self._nodes.get(key)
        if node is None:
            return {}
        children = [n for n in self._nodes.values() if n.parent_id == key]
        # R1 P2-3：顶层**叶子**调用不产生组合证据（返回 {}，attach 侧零键漂移
        # —— 非嵌套路径逐字节兼容）。顶层父行（有直接子调用）保留 depth+children。
        if node.depth == 0 and not children:
            return {}
        out: dict[str, Any] = {"depth": node.depth}
        if node.parent_id:
            out["parent_tool_call_id"] = node.parent_id[:160]
        if children:
            # 直接子调用计数（任意深度节点的父行都可读；孙子不入本级）。
            out["children"] = {
                "total": len(children),
                "ok": sum(1 for c in children if c.status == STATUS_OK),
                "failed": sum(1 for c in children if c.status == STATUS_FAILED),
                "cancelled": sum(1 for c in children if c.status == STATUS_CANCELLED),
            }
        return out

    def summary(self) -> dict[str, Any]:
        """turn 级组合摘要（task_complete / journal detail；有界封闭字段）。"""
        nested = [n for n in self._nodes.values() if n.depth >= 1]
        running = sum(1 for n in self._nodes.values() if n.status == STATUS_RUNNING)
        incomplete = bool(running or self._rejected_count)
        out: dict[str, Any] = {
            "budget": self.budget.to_dict(),
            "parents": sum(1 for n in self._nodes.values() if n.depth == 0),
            "parents_cancelled": sum(
                1 for n in self._nodes.values()
                if n.depth == 0 and n.status == STATUS_CANCELLED
            ),
            "nested_calls": len(nested),
            "nested_ok": sum(1 for n in nested if n.status == STATUS_OK),
            "nested_failed": sum(1 for n in nested if n.status == STATUS_FAILED),
            "nested_cancelled": sum(1 for n in nested if n.status == STATUS_CANCELLED),
            "nested_rejected": self._rejected_count,
            "unknown_completions": min(self._unknown_completions, 9999),
            "output_bytes": self._output_bytes,
            "wall_ms": int((time.monotonic() - self._started_monotonic) * 1000),
            "incomplete": incomplete,
        }
        reason = self._last_reject_reason or (REJECT_WALL if running else "")
        if incomplete and reason:
            out["incomplete_reason"] = reason[:64]
        return out

    # -- 内部 ---------------------------------------------------------------

    def _evict_oldest_terminal(self) -> bool:
        """逐出最老终态节点（无 running 子节点）为节点帽腾位；成功返回 True。"""
        for key, node in list(self._nodes.items()):
            if node.status == STATUS_RUNNING:
                continue
            if any(
                child.parent_id == key and child.status == STATUS_RUNNING
                for child in self._nodes.values()
            ):
                continue
            self._nodes.pop(key, None)
            return True
        return False

    def _reject(self, admission: Admission, call_id: str = "") -> Admission:
        self._rejected_count += 1
        self._last_reject_reason = admission.reason_code
        # 有界记录被拒 id（≤256）：同一 id 的第二次注册（双源）拿到同一裁决，
        # 不重复计数；其后续 vendor end 事件不再计入 unknown_completions。
        if admission.reason_code != "EMPTY_CALL_ID" and call_id:
            key = _node_key(call_id)
            if len(self._rejected_admissions) >= 256:
                self._rejected_admissions.pop(next(iter(self._rejected_admissions)), None)
            self._rejected_admissions[key] = admission
        return admission

    def _nested_count(self) -> int:
        return sum(1 for n in self._nodes.values() if n.depth >= 1)


# ---------------------------------------------------------------------------
# per-session tracker 注册表（进程内；turn 换代即替换；上限有界）。
# ---------------------------------------------------------------------------

_trackers: dict[str, tuple[str, CompositionTracker]] = {}


def tracker_for(session_id: str, turn_id: str) -> CompositionTracker:
    """取（或建）当前 turn 的 tracker。turn 换代 → 旧 tracker 丢弃（终态
    披露已随该 turn 的 SSE/journal 落地，内存态不跨 turn）。"""
    existing = _trackers.get(session_id)
    if existing is not None and existing[0] == turn_id:
        return existing[1]
    if len(_trackers) >= _MAX_TRACKERS and existing is None:
        # 简单有界：满时逐出最旧一条（dict 保插入序）。
        _trackers.pop(next(iter(_trackers)), None)
    tracker = CompositionTracker(session_id, turn_id)
    _trackers[session_id] = (turn_id, tracker)
    return tracker


def pop_tracker(session_id: str) -> Optional[CompositionTracker]:
    """turn 清理（_cleanup_turn_state）时取走 tracker（调用方可先落终态投影）。"""
    entry = _trackers.pop(session_id, None)
    return entry[1] if entry is not None else None


def peek_tracker(session_id: str) -> Optional[CompositionTracker]:
    entry = _trackers.get(session_id)
    return entry[1] if entry is not None else None
