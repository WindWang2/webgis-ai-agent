"""pi_composition 核心单测（GOAL-20261201-01 WP02/WP03/WP04/WP06）。

纯进程内：不起 vendor、不落 DB。契约点：
- 资格封闭分类（read/output/interactive/mutating/blocked + typed reason）；
- 父子关系只来自 vendor 嵌套 id + tracker 内已注册父（未知父 → 顶层）；
- 预算只能收紧（env 夹回硬上限；超限拒新调用不打断运行分支）；
- complete 幂等 / 无 start 的 end 诚实计数；
- receipts 三投影有界、additive、失败不阻断。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

import pytest

from app.services.chat.pi_composition import (
    CompositionBudget,
    CompositionTracker,
    attach_composition_to_response,
    classify_tool,
    composition_detail,
    parse_parent_id,
    peek_tracker,
    pop_tracker,
    tracker_for,
)
from app.services.chat.pi_composition.tracker import (
    REJECT_CHILDREN,
    REJECT_DEPTH,
    REJECT_MUTATING_NESTED,
    REJECT_OUTPUT,
    REJECT_WALL,
    _HARD_MAX_CHILDREN,
    _HARD_MAX_DEPTH,
    _HARD_MAX_OUTPUT_BYTES,
)
from app.tools.descriptor import SideEffectClass, ToolStatus


# ---------------------------------------------------------------------------
# fake registry：descriptor 形状与 app.tools.descriptor.ToolDescriptor 对齐。
# ---------------------------------------------------------------------------

@dataclass
class _FakeDesc:
    side_effect: SideEffectClass = SideEffectClass.PURE
    tier: int = 1
    effective_security_tier: int = 0
    model_visible: bool = True
    status: ToolStatus = ToolStatus.STABLE


class _FakeRegistry:
    def __init__(self, tools: dict[str, _FakeDesc]) -> None:
        self._tools = tools

    def descriptor(self, name: str) -> _FakeDesc:
        if name not in self._tools:
            raise KeyError(name)
        return self._tools[name]

    def list_tools(self) -> list[str]:
        return sorted(self._tools)


def _registry(**overrides: _FakeDesc) -> _FakeRegistry:
    tools: dict[str, _FakeDesc] = {
        "read_tool": _FakeDesc(side_effect=SideEffectClass.CACHEABLE_READ),
        "compute_tool": _FakeDesc(side_effect=SideEffectClass.DETERMINISTIC_COMPUTE),
        "pure_tool": _FakeDesc(side_effect=SideEffectClass.PURE),
        "artifact_tool": _FakeDesc(side_effect=SideEffectClass.ARTIFACT_CREATION),
        "mutate_tool": _FakeDesc(side_effect=SideEffectClass.STATE_MUTATION),
        "external_tool": _FakeDesc(side_effect=SideEffectClass.EXTERNAL_SIDE_EFFECT),
        "destructive_tool": _FakeDesc(side_effect=SideEffectClass.DESTRUCTIVE, tier=1),
        "tier3_tool": _FakeDesc(side_effect=SideEffectClass.PURE, tier=3),
        "sec3_tool": _FakeDesc(side_effect=SideEffectClass.PURE, effective_security_tier=3),
        "hidden_tool": _FakeDesc(side_effect=SideEffectClass.PURE, model_visible=False),
        "unavailable_tool": _FakeDesc(
            side_effect=SideEffectClass.PURE, status=ToolStatus.EXTERNAL_UNAVAILABLE,
        ),
        "unclassified_tool": _FakeDesc(side_effect=SideEffectClass.UNCLASSIFIED),
        "webgis_user_decision": _FakeDesc(side_effect=SideEffectClass.PURE),
    }
    tools.update(overrides)
    return _FakeRegistry(tools)


# ---------------------------------------------------------------------------
# eligibility（WP02）
# ---------------------------------------------------------------------------

class TestEligibility:
    def test_read_classes(self) -> None:
        reg = _registry()
        for name in ("read_tool", "compute_tool", "pure_tool"):
            elig = classify_tool(reg, name)
            assert elig.cls == "read", name
            assert elig.nested_allowed

    def test_artifact_creation_is_output_and_allowed(self) -> None:
        elig = classify_tool(_registry(), "artifact_tool")
        assert elig.cls == "output"
        assert elig.nested_allowed

    def test_interactive_front_door(self) -> None:
        elig = classify_tool(_registry(), "webgis_user_decision")
        assert elig.cls == "interactive"
        assert elig.nested_allowed

    def test_mutating_rejected_reasons_closed_vocabulary(self) -> None:
        reg = _registry()
        assert classify_tool(reg, "mutate_tool").reasons == ("SIDE_EFFECT_STATE_MUTATION",)
        assert classify_tool(reg, "external_tool").reasons == ("SIDE_EFFECT_EXTERNAL",)
        assert classify_tool(reg, "destructive_tool").reasons == ("SIDE_EFFECT_DESTRUCTIVE",)
        for name in ("mutate_tool", "external_tool", "destructive_tool"):
            assert not classify_tool(reg, name).nested_allowed

    def test_blocked_reasons(self) -> None:
        reg = _registry()
        assert "TIER3" in classify_tool(reg, "tier3_tool").reasons
        assert "TIER3" in classify_tool(reg, "sec3_tool").reasons
        assert "NOT_MODEL_VISIBLE" in classify_tool(reg, "hidden_tool").reasons
        assert "EXTERNAL_UNAVAILABLE" in classify_tool(reg, "unavailable_tool").reasons
        assert classify_tool(reg, "no_such_tool").reasons == ("UNKNOWN_TOOL",)

    def test_unclassified_is_conservative_mutating(self) -> None:
        # 无法安全推断 → 保守（与上游 annotation 缺席=非只读默认一致）。
        elig = classify_tool(_registry(), "unclassified_tool")
        assert elig.cls == "mutating"
        assert not elig.nested_allowed

    def test_descriptor_absent_is_blocked_not_raise(self) -> None:
        class _Boom:
            def descriptor(self, name: str) -> None:
                raise RuntimeError("registry unavailable")

        elig = classify_tool(_Boom(), "anything")
        assert elig.cls == "blocked"


# ---------------------------------------------------------------------------
# id 约定与父子解析（WP03）
# ---------------------------------------------------------------------------

class TestNestedId:
    def test_vendor_nested_ids(self) -> None:
        assert parse_parent_id("call_abc/1") == "call_abc"
        assert parse_parent_id("call_abc/1/2") == "call_abc/1"  # 深层嵌套链
        assert parse_parent_id("call_abc/12") == "call_abc"

    def test_top_level_ids(self) -> None:
        assert parse_parent_id("call_abc") is None
        assert parse_parent_id("toolu_01xyz") is None
        assert parse_parent_id("") is None
        assert parse_parent_id("call/abc") is None  # 非数字段不命中
        assert parse_parent_id("call_abc/") is None

    def test_unknown_parent_creates_provisional_parent(self) -> None:
        """父未注册（codemode 等 vendor 内置工具无宿主回调）：按 vendor id
        约定建 provisional 父 —— 子 depth 正确、nested 闸生效（fail-closed；
        占位不影响任何会话数据，仅本地树/预算）。"""
        tracker = CompositionTracker("s", "t")
        adm = tracker.register_call("ghost/1", "read_tool", _registry())
        assert adm.allowed
        assert adm.parent_id == "ghost"
        assert adm.depth == 1
        assert tracker._nodes["ghost"].provisional is True

    def test_depth_chain_and_envelope(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "artifact_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.register_call("root/1/1", "pure_tool", reg)
        # children 计数只含**直接**子调用（孙子归各自父行）。
        assert tracker.envelope_for("root") == {
            "depth": 0,
            "children": {"total": 1, "ok": 0, "failed": 0, "cancelled": 0},
        }
        assert tracker.envelope_for("root/1") == {
            "depth": 1,
            "parent_tool_call_id": "root",
            "children": {"total": 1, "ok": 0, "failed": 0, "cancelled": 0},
        }
        assert tracker.envelope_for("root/1/1")["depth"] == 2
        assert tracker.envelope_for("unregistered") == {}


# ---------------------------------------------------------------------------
# 预算（WP04）
# ---------------------------------------------------------------------------

class TestBudgets:
    def test_env_clamps_to_hard_caps_and_no_disable(self, monkeypatch) -> None:
        monkeypatch.setenv("PI_COMPOSITION_MAX_DEPTH", "999")
        monkeypatch.setenv("PI_COMPOSITION_MAX_CHILDREN", "0")
        monkeypatch.setenv("PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES", "-5")
        monkeypatch.setenv("PI_COMPOSITION_MAX_WALL_S", "10")
        b = CompositionBudget.from_env()
        assert b.max_depth == _HARD_MAX_DEPTH
        assert b.max_children == _HARD_MAX_CHILDREN  # 0 不可关闭 → 夹回硬上限
        assert b.max_output_bytes == _HARD_MAX_OUTPUT_BYTES
        assert b.max_wall_s == 10  # 合法收紧生效

    def test_depth_exceeded_rejects_new_only(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=1, max_children=32,
                                   max_output_bytes=10**9, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        assert tracker.register_call("root", "pure_tool", reg).allowed
        assert tracker.register_call("root/1", "read_tool", reg).allowed
        adm = tracker.register_call("root/1/1", "pure_tool", reg)
        assert not adm.allowed and adm.reason_code == REJECT_DEPTH
        # 已运行分支不受影响：root 仍可正常完成。
        tracker.complete_call("root", ok=True, output_bytes=10)
        assert tracker.summary()["parents"] == 1

    def test_children_budget(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=8, max_children=2,
                                   max_output_bytes=10**9, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        tracker.register_call("root", "pure_tool", reg)
        assert tracker.register_call("root/1", "read_tool", reg).allowed
        assert tracker.register_call("root/2", "read_tool", reg).allowed
        adm = tracker.register_call("root/3", "read_tool", reg)
        assert not adm.allowed and adm.reason_code == REJECT_CHILDREN
        # 顶层调用不受 children 帽限制。
        assert tracker.register_call("root_b", "pure_tool", reg).allowed

    def test_output_bytes_budget_accumulates_on_complete(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=8, max_children=32,
                                   max_output_bytes=100, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.complete_call("root/1", ok=True, output_bytes=100)
        adm = tracker.register_call("root/2", "read_tool", reg)
        assert not adm.allowed and adm.reason_code == REJECT_OUTPUT
        assert tracker.summary()["output_bytes"] == 100

    def test_output_bytes_clamped_to_budget_per_call(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=8, max_children=32,
                                   max_output_bytes=100, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.complete_call("root/1", ok=True, output_bytes=10**9)
        assert tracker.summary()["output_bytes"] == 100

    def test_wall_budget_nested_only(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=8, max_children=32,
                                   max_output_bytes=10**9, max_wall_s=0)
        tracker = CompositionTracker("s", "t", budget)
        # 顶层不受组合墙钟约束（turn 预算治理）；嵌套调用立即超限。
        assert tracker.register_call("root", "pure_tool", reg).allowed
        adm = tracker.register_call("root/1", "read_tool", reg)
        assert not adm.allowed and adm.reason_code == REJECT_WALL

    def test_nested_mutating_rejected_but_top_level_passes(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        # 顶层 mutating：资格层不拦（既有 tier/confirm 闸负责）。
        assert tracker.register_call("top", "mutate_tool", reg).allowed
        adm = tracker.register_call("top/1", "mutate_tool", reg)
        assert not adm.allowed and adm.reason_code == REJECT_MUTATING_NESTED
        assert tracker.summary()["nested_rejected"] == 1


# ---------------------------------------------------------------------------
# 完成语义（WP03 边界）
# ---------------------------------------------------------------------------

class TestCompletion:
    def test_complete_idempotent_and_unknown_counted(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.complete_call("root/1", ok=True, output_bytes=5)
        tracker.complete_call("root/1", ok=True, output_bytes=999)  # 重复 end 不覆盖
        tracker.complete_call("ghost", ok=True)  # 无 start 的 end
        s = tracker.summary()
        assert s["output_bytes"] == 5
        assert s["unknown_completions"] == 1

    def test_cancelled_and_failed_terminal_states(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.register_call("root/2", "read_tool", reg)
        tracker.complete_call("root/1", ok=False, error_code="TOOL_ERROR")
        tracker.complete_call("root/2", cancelled=True)
        tracker.mark_cancelled_pending()  # root 仍 running → cancelled
        s = tracker.summary()
        assert s["nested_failed"] == 1
        assert s["nested_cancelled"] == 1  # root/2；root 是顶层 → parents_cancelled
        assert s["parents_cancelled"] == 1
        assert not s["incomplete"]

    def test_incomplete_on_reject_or_running(self) -> None:
        reg = _registry()
        budget = CompositionBudget(max_depth=1, max_children=32,
                                   max_output_bytes=10**9, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.register_call("root/1/1", "read_tool", reg)  # depth 拒绝
        s = tracker.summary()
        assert s["incomplete"] and s["incomplete_reason"] == REJECT_DEPTH


# ---------------------------------------------------------------------------
# summary/receipt 投影（WP06）
# ---------------------------------------------------------------------------

class TestReceipts:
    def test_summary_bounded_closed_fields(self) -> None:
        tracker = CompositionTracker("s", "t")
        s = tracker.summary()
        allowed = {
            "budget", "parents", "parents_cancelled", "nested_calls", "nested_ok", "nested_failed",
            "nested_cancelled", "nested_rejected", "unknown_completions",
            "output_bytes", "wall_ms", "incomplete", "incomplete_reason",
        }
        assert set(s) <= allowed

    def test_composition_detail_bounded_and_additive(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.complete_call("root/1", ok=True)
        detail = composition_detail(tracker, call_id="root", tool_name="pure_tool",
                                    event="tool_succeeded")
        assert detail["event"] == "tool_succeeded"
        assert detail["call"]["children"]["total"] == 1
        assert "budget" not in detail["turn_summary"]
        assert len(json.dumps(detail, ensure_ascii=False)) < 900

    def test_composition_detail_none_tracker(self) -> None:
        assert composition_detail(None) == {}

    def test_attach_composition_additive(self) -> None:
        class _Resp:
            def __init__(self) -> None:
                self.details = {"resultAbi": {"abi": "pi_result.v1", "status": "ok"}}

        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        resp = _Resp()
        attach_composition_to_response(resp, tracker, "root")
        assert resp.details["resultAbi"]["composition"]["depth"] == 0

    def test_attach_without_result_abi_is_noop(self) -> None:
        class _Resp:
            details = {"raw": "legacy"}

        tracker = CompositionTracker("s", "t")
        resp = _Resp()
        attach_composition_to_response(resp, tracker, "x")
        assert "resultAbi" not in resp.details

    def test_attach_shrinks_composition_over_budget(self) -> None:
        """envelope 已接近 4KB → composition 先裁 children 再整键，绝不超 4KB。"""
        from app.services.chat.pi_result_abi import _ENVELOPE_MAX_BYTES

        class _Resp:
            def __init__(self) -> None:
                self.details = {
                    "resultAbi": {
                        "abi": "pi_result.v1", "status": "ok",
                        # 预算填充：逼近 4KB，迫使 composition 进入收缩序。
                        "summary": "x" * 4020,
                    },
                }

        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        resp = _Resp()
        attach_composition_to_response(resp, tracker, "root")
        raw = json.dumps(resp.details["resultAbi"], ensure_ascii=False)
        assert len(raw.encode("utf-8")) <= _ENVELOPE_MAX_BYTES
        comp = resp.details["resultAbi"].get("composition")
        assert comp is None or "children" not in comp


# ---------------------------------------------------------------------------
# tracker 注册表（turn 换代 / 清理 / 有界）
# ---------------------------------------------------------------------------

class TestRegistryScope:
    def test_turn_replacement_and_pop(self) -> None:
        t1 = tracker_for("sess", "turn-1")
        assert peek_tracker("sess") is t1
        t2 = tracker_for("sess", "turn-2")
        assert t2 is not t1
        assert peek_tracker("sess") is t2
        assert pop_tracker("sess") is t2
        assert pop_tracker("sess") is None

    def test_registry_bounded(self, monkeypatch) -> None:
        monkeypatch.setenv("PI_COMPOSITION_MAX_DEPTH", "3")
        for i in range(200):
            tracker_for(f"sess-{i}", "t")
        from app.services.chat.pi_composition import tracker as tracker_mod

        assert len(tracker_mod._trackers) <= 128
        for i in range(200):
            pop_tracker(f"sess-{i}")


# ---------------------------------------------------------------------------
# kernel detail 组合（桥接注入的输入形状预演）
# ---------------------------------------------------------------------------

class TestKernelDetailShape:
    def test_detail_includes_call_and_turn_summary(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        detail = composition_detail(tracker, call_id="root/1", event="tool_started")
        assert detail["call"] == {"depth": 1, "parent_tool_call_id": "root"}
        assert detail["turn_summary"]["nested_calls"] == 1

    @pytest.mark.parametrize("event", ["tool_started", "tool_succeeded", "tool_failed"])
    def test_event_field_bounded(self, event: str) -> None:
        detail = composition_detail(CompositionTracker("s", "t"), event=event)
        assert detail["event"] == event


def _unused(*args: Any, **kwargs: Any) -> None:  # pragma: no cover
    _ = field, Optional


# ---------------------------------------------------------------------------
# 双源注册（事件泵 + HTTP 回调）：幂等 / provisional 父 / 顶层预算豁免。
# ---------------------------------------------------------------------------

class TestDualSourceRegistration:
    def test_idempotent_register_does_not_duplicate(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        a1 = tracker.register_call("root", "pure_tool", reg)
        a2 = tracker.register_call("root", "pure_tool", reg)
        assert a1.allowed and a2.allowed
        assert len(tracker._nodes) == 1
        assert tracker.summary()["parents"] == 1

    def test_provisional_parent_upgraded_by_later_registration(self) -> None:
        """codemode 无 HTTP 回调：子调用先到 → provisional 父；事件泵后
        补注册真实父 → 升级身份、深度不变。"""
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        child = tracker.register_call("call_codemode/1", "read_tool", reg)
        assert child.allowed and child.depth == 1
        assert tracker.envelope_for("call_codemode")["depth"] == 0
        parent = tracker.register_call("call_codemode", "codemode", reg)
        assert parent.allowed and parent.depth == 0
        node = tracker._nodes["call_codemode"]
        assert node.name == "codemode"
        assert node.provisional is False
        assert tracker.envelope_for("call_codemode/1") == {
            "depth": 1, "parent_tool_call_id": "call_codemode",
        }

    def test_top_level_not_rejected_by_composition_output_budget(self) -> None:
        """组合输出预算只限额嵌套子调用；顶层调用不被组合历史拒绝。"""
        reg = _registry()
        budget = CompositionBudget(max_depth=8, max_children=32,
                                   max_output_bytes=100, max_wall_s=10**9)
        tracker = CompositionTracker("s", "t", budget)
        tracker.register_call("root", "pure_tool", reg)
        tracker.register_call("root/1", "read_tool", reg)
        tracker.complete_call("root/1", ok=True, output_bytes=100)
        # 嵌套被拒 —— 顶层仍放行。
        assert not tracker.register_call("root/2", "read_tool", reg).allowed
        assert tracker.register_call("root_b", "pure_tool", reg).allowed

    def test_event_helper_registers_start_and_completes_end(self) -> None:
        import app.agent_pi_bridge as bridge_mod

        from app.services.chat.pi_composition import pop_tracker

        reg = _registry()
        previous = bridge_mod.try_get_tool_registry()
        bridge_mod.set_tool_registry(reg)
        sid = "sess-event-helper"
        try:
            bridge_mod._record_composition_event(sid, "turn-ev", {
                "type": "tool_execution_start",
                "toolCallId": "call_cm", "toolName": "codemode",
            })
            bridge_mod._record_composition_event(sid, "turn-ev", {
                "type": "tool_execution_start",
                "toolCallId": "call_cm/1", "toolName": "read_tool",
                "parentToolCallId": "call_cm",
            })
            bridge_mod._record_composition_event(sid, "turn-ev", {
                "type": "tool_execution_end",
                "toolCallId": "call_cm/1", "toolName": "read_tool",
                "parentToolCallId": "call_cm", "isError": False,
            })
            tracker = peek_tracker(sid)
            assert tracker is not None
            summary = tracker.summary()
            assert summary["parents"] == 1
            assert summary["nested_calls"] == 1
            assert summary["nested_ok"] == 1
        finally:
            pop_tracker(sid)
            if previous is not None:
                bridge_mod.set_tool_registry(previous)


# ---------------------------------------------------------------------------
# journal 重建（WP06/WP07）：不依赖新字段，纯派生。
# ---------------------------------------------------------------------------

class TestJournalProjection:
    def _events(self):
        return [
            {"kind": "tool_started", "causal_id": "call_root", "detail": {}},
            {"kind": "tool_started", "causal_id": "call_root/1", "detail": {}},
            {"kind": "tool_succeeded", "causal_id": "call_root/1", "detail": {}},
            {"kind": "tool_started", "causal_id": "call_root/2", "detail": {}},
            {"kind": "tool_failed", "causal_id": "call_root/2", "detail": {}},
            {"kind": "tool_succeeded", "causal_id": "call_root", "detail": {}},
        ]

    def test_rebuild_matches_tracker_shape(self) -> None:
        from app.services.chat.pi_composition.journal_projection import (
            composition_summary_from_events,
        )

        summary = composition_summary_from_events(self._events())
        assert summary["parents"] == 1
        assert summary["nested_calls"] == 2
        assert summary["nested_ok"] == 1
        assert summary["nested_failed"] == 1
        assert summary["incomplete"] is False
        assert summary["source"] == "journal"

    def test_unknown_parent_and_unclosed(self) -> None:
        from app.services.chat.pi_composition.journal_projection import (
            composition_summary_from_events,
        )

        events = [
            {"kind": "tool_started", "causal_id": "ghost/1", "detail": {}},
            {"kind": "tool_succeeded", "causal_id": "ghost/1", "detail": {}},
            {"kind": "tool_started", "causal_id": "root", "detail": {}},
            {"kind": "tool_failed", "causal_id": "root/9", "detail": {}},  # 无 start
        ]
        summary = composition_summary_from_events(events)
        # ghost/1 父不在序 → provisional 父占位（depth 0）+ 子 depth 1；
        # root 未闭合 → incomplete；root/9 无 start 的 end → unknown。
        assert summary["parents"] == 2
        assert summary["nested_calls"] == 1
        assert summary["unknown_completions"] == 1
        assert summary["incomplete"] is True
        assert summary["incomplete_reason"] == "UNCLOSED_STEPS"

    def test_tracker_and_journal_agree_on_tree_shape(self) -> None:
        """同一事实：tracker 终态摘要与 journal 重建的树形计数一致。"""
        from app.services.chat.pi_composition.journal_projection import (
            composition_summary_from_events,
        )

        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("call_root", "pure_tool", reg)
        tracker.register_call("call_root/1", "read_tool", reg)
        tracker.complete_call("call_root/1", ok=True)
        tracker.register_call("call_root/2", "read_tool", reg)
        tracker.complete_call("call_root/2", ok=False)
        tracker.complete_call("call_root", ok=True)
        live = tracker.summary()
        rebuilt = composition_summary_from_events([
            {"kind": "tool_started", "causal_id": "call_root"},
            {"kind": "tool_started", "causal_id": "call_root/1"},
            {"kind": "tool_succeeded", "causal_id": "call_root/1"},
            {"kind": "tool_started", "causal_id": "call_root/2"},
            {"kind": "tool_failed", "causal_id": "call_root/2"},
            {"kind": "tool_succeeded", "causal_id": "call_root"},
        ])
        for key in ("parents", "nested_calls", "nested_ok", "nested_failed"):
            assert live[key] == rebuilt[key], key
        assert live["incomplete"] == rebuilt["incomplete"]


class TestRejectedCompletionAccounting:
    def test_rejected_call_end_not_counted_as_unknown(self) -> None:
        """被拒子调用的 vendor end 事件不污染 unknown_completions。"""
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        adm = tracker.register_call("root/1", "mutate_tool", reg)
        assert not adm.allowed
        tracker.complete_call("root/1", ok=False)  # vendor end for rejected child
        s = tracker.summary()
        assert s["nested_rejected"] == 1
        assert s["unknown_completions"] == 0

    def test_empty_call_id_not_tracked(self) -> None:
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        adm = tracker.register_call("", "pure_tool", reg)
        assert not adm.allowed and adm.reason_code == "EMPTY_CALL_ID"
        assert tracker.summary()["parents"] == 0


class TestRejectionIdempotency:
    def test_dual_source_rejection_counted_once(self) -> None:
        """同一嵌套 id 经事件泵 + HTTP 回调双注册 → 只拒绝/计数一次。"""
        reg = _registry()
        tracker = CompositionTracker("s", "t")
        tracker.register_call("root", "pure_tool", reg)
        first = tracker.register_call("root/1", "mutate_tool", reg)
        second = tracker.register_call("root/1", "mutate_tool", reg)
        assert not first.allowed and not second.allowed
        assert first.reason_code == second.reason_code == REJECT_MUTATING_NESTED
        assert tracker.summary()["nested_rejected"] == 1
        # 其 vendor end 也不计 unknown。
        tracker.complete_call("root/1", ok=False)
        assert tracker.summary()["unknown_completions"] == 0
