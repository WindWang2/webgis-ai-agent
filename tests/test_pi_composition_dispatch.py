"""组合执行 dispatch 接线（GOAL-20261201-01 WP03/WP04/WP05/WP06）。

真实 ``dispatch_tool``（真实 ToolDispatchService / registry / 回调分类），
只 mock 外部世界（工具函数本身是本地计数器）。覆盖：

- 顶层调用零行为变化（无父字段、工具真执行）；
- 嵌套 id ``<parent>/<n>`` → tracker 父子 + resultAbi.composition 加性键；
- 未知父（伪造/迟到嵌套 id）→ 本地 provisional 父占位（fail-closed；不跨会话）；
- nested mutating → typed ``MUTATING_NESTED_REJECTED``（工具不执行）；
- 顶层 mutating 不被组合层拒绝（既有闸序负责）；
- 深度预算 → typed ``COMPOSITION_DEPTH_EXCEEDED``；
- turn 级 summary 经 tracker 可读（task_complete 投影的输入）。
"""
from __future__ import annotations

import pytest

from app.agent_pi_bridge import (
    PiToolRequest,
    dispatch_tool,
    set_tool_registry,
)
from app.services.chat.pi_composition import peek_tracker, pop_tracker
from app.tools.registry import ToolRegistry

READ_TOOL = "comp_test_read"
READ_TOOL_2 = "comp_test_read2"
MUTATE_TOOL = "comp_test_mutate"


@pytest.fixture()
def registry():
    reg = ToolRegistry()
    hits = {"read": [], "read2": [], "mutate": []}

    def read_tool(**_kwargs):
        hits["read"].append(True)
        return {"success": True, "summary": "read ok"}

    def read_tool_2(**_kwargs):
        hits["read2"].append(True)
        return {"success": True, "summary": "read2 ok"}

    def mutate_tool(**_kwargs):
        hits["mutate"].append(True)
        return {"success": True, "summary": "mutate ok"}

    for name, fn in ((READ_TOOL, read_tool), (READ_TOOL_2, read_tool_2)):
        reg.register(
            name, name, fn,
            parameters={"type": "object", "properties": {}},
            side_effect="cacheable_read",
        )
    reg.register(
        MUTATE_TOOL, "mutate", mutate_tool,
        parameters={"type": "object", "properties": {}},
        side_effect="state_mutation",
    )
    set_tool_registry(reg)
    reg._test_hits = hits  # type: ignore[attr-defined]
    yield reg
    for sid in ("sess-c1", "sess-c2", "sess-c3", "sess-c4", "sess-c5",
                "sess-c6", "sess-c7", "sess-c8", "sess-c9",
                "sess-comp-dispatch-direct"):
        pop_tracker(sid)


def _req(call_id: str, name: str, session: str, turn: str, args: dict | None = None):
    return PiToolRequest(
        toolCallId=call_id,
        name=name,
        arguments=args or {},
        sessionId=session,
        verifiedTurnId=turn,
    )


@pytest.mark.asyncio
async def test_top_level_call_unchanged_and_envelope_depth_zero(registry):
    resp = await dispatch_tool(
        _req("call_comp_t1", READ_TOOL, "sess-c1", "turn-c1")
    )
    assert not resp.isError, resp.content
    assert registry._test_hits["read"] == [True]
    # R1 P2-3：顶层叶子调用不产生组合键（非嵌套路径逐字节兼容）。
    assert "composition" not in (resp.details or {}).get("resultAbi", {})


@pytest.mark.asyncio
async def test_nested_call_tracks_parent_and_executes(registry):
    root = await dispatch_tool(
        _req("call_comp_t2", READ_TOOL, "sess-c2", "turn-c2")
    )
    assert not root.isError, root.content
    child = await dispatch_tool(
        _req("call_comp_t2/1", READ_TOOL_2, "sess-c2", "turn-c2")
    )
    assert not child.isError, child.content
    assert registry._test_hits["read"] == [True]
    assert registry._test_hits["read2"] == [True]
    comp = (child.details or {}).get("resultAbi", {}).get("composition")
    assert comp == {"depth": 1, "parent_tool_call_id": "call_comp_t2"}
    # 父行 envelope 反映直接子调用计数。
    tracker = peek_tracker("sess-c2")
    assert tracker is not None
    assert tracker.envelope_for("call_comp_t2")["children"]["total"] == 1
    summary = tracker.summary()
    assert summary["nested_calls"] == 1 and summary["nested_ok"] == 1


@pytest.mark.asyncio
async def test_unknown_parent_gets_provisional_parent(registry):
    """父未注册（vendor 内置 parent 无 HTTP 回调 / 竞态窗口）：按 vendor id
    约定建 provisional 父 —— 子 depth=1、nested 闸生效（fail-closed），
    占位不伪造工具身份（name 为空，receipt 只有 depth/parent id）。"""
    resp = await dispatch_tool(
        _req("ghost_parent/1", READ_TOOL, "sess-c3", "turn-c3")
    )
    assert not resp.isError, resp.content
    comp = (resp.details or {}).get("resultAbi", {}).get("composition")
    assert comp == {"depth": 1, "parent_tool_call_id": "ghost_parent"}
    tracker = peek_tracker("sess-c3")
    assert tracker is not None
    assert tracker._nodes["ghost_parent"].provisional is True


@pytest.mark.asyncio
async def test_nested_mutating_rejected_with_typed_reason(registry):
    await dispatch_tool(
        _req("call_comp_t4", READ_TOOL, "sess-c4", "turn-c4")
    )
    resp = await dispatch_tool(
        _req("call_comp_t4/1", MUTATE_TOOL, "sess-c4", "turn-c4")
    )
    assert resp.isError, resp.content
    assert registry._test_hits["mutate"] == []  # 工具绝不执行
    assert resp.details.get("error") == "MUTATING_NESTED_REJECTED"
    assert "top level" in resp.content[0]["text"]
    assert resp.details.get("depth") == 1


@pytest.mark.asyncio
async def test_top_level_mutating_not_rejected_by_composition(registry):
    """组合层不拦顶层 mutating —— 既有 tier/confirm/proposal 闸是权威。"""
    resp = await dispatch_tool(
        _req("call_comp_t5", MUTATE_TOOL, "sess-c5", "turn-c5")
    )
    assert not resp.isError, resp.content
    assert registry._test_hits["mutate"] == [True]


@pytest.mark.asyncio
async def test_depth_budget_rejects_new_nested_call(monkeypatch, registry):
    # 预算在 tracker 构造时读取 —— 本 turn 首个调用前设置。
    monkeypatch.setenv("PI_COMPOSITION_MAX_DEPTH", "1")
    await dispatch_tool(
        _req("call_comp_t6", READ_TOOL, "sess-c6", "turn-c6")
    )
    lvl1 = await dispatch_tool(
        _req("call_comp_t6/1", READ_TOOL_2, "sess-c6", "turn-c6")
    )
    assert not lvl1.isError, lvl1.content
    lvl2 = await dispatch_tool(
        _req("call_comp_t6/1/2", READ_TOOL, "sess-c6", "turn-c6")
    )
    assert lvl2.isError
    assert lvl2.details.get("error") == "COMPOSITION_DEPTH_EXCEEDED"
    # 已运行分支不受影响：顶层调用仍可执行。
    again = await dispatch_tool(
        _req("call_comp_t6b", READ_TOOL, "sess-c6", "turn-c6")
    )
    assert not again.isError, again.content


@pytest.mark.asyncio
async def test_direct_call_without_verified_turn_is_untracked(registry):
    """直连调用（无 verified turn）零行为变化：不入 tracker、无组合键。"""
    resp = await dispatch_tool(PiToolRequest(
        toolCallId="call_direct_1",
        name=READ_TOOL,
        arguments={},
        sessionId="sess-comp-dispatch-direct",
    ))
    assert not resp.isError, resp.content
    assert peek_tracker("sess-comp-dispatch-direct") is None
    assert "composition" not in (resp.details or {}).get("resultAbi", {})


FAIL_TOOL = "comp_test_fail"


@pytest.mark.asyncio
async def test_failed_nested_call_can_retry_with_same_args(registry):
    """失败重试（WP07）：dispatch dedup 对失败调用释放占位 —— 同参重试
    **真实执行**（组合内「补做失败子步骤」）；成功后同参才被 repeated 短路。"""
    def _fail(**_kwargs):
        registry._test_hits["fail"].append(True)
        raise RuntimeError("deliberate failure")

    registry.register(
        FAIL_TOOL, "fail", _fail,
        parameters={"type": "object", "properties": {}},
        side_effect="cacheable_read",
    )
    registry._test_hits["fail"] = []

    root = await dispatch_tool(
        _req("call_comp_t7", READ_TOOL, "sess-c7", "turn-c7")
    )
    assert not root.isError, root.content
    first = await dispatch_tool(
        _req("call_comp_t7/1", FAIL_TOOL, "sess-c7", "turn-c7")
    )
    assert first.isError
    retry = await dispatch_tool(
        _req("call_comp_t7/2", FAIL_TOOL, "sess-c7", "turn-c7")
    )
    assert retry.isError
    assert registry._test_hits["fail"] == [True, True]  # 重试真实执行
    tracker = peek_tracker("sess-c7")
    assert tracker is not None
    assert tracker.summary()["nested_failed"] == 2


STRICT_TOOL = "comp_test_strict"


@pytest.mark.asyncio
async def test_pump_resolves_proxy_name_before_registration(registry):
    """R1 P2-1：事件泵按 webgis_execute 的 args.toolName 解析真实身份，
    嵌套只读长尾调用不被误判 blocked/mutating；无法解析则跳过（HTTP 权威）。"""
    from app.agent_pi_bridge import _record_composition_event

    registry.register(
        STRICT_TOOL, "strict",
        lambda **_: {"success": True, "summary": "ok"},
        parameters={"type": "object", "properties": {}},
        side_effect="cacheable_read",
    )
    sid = "sess-c8"
    _record_composition_event(sid, "turn-c8", {
        "type": "tool_execution_start", "toolCallId": "call_cm",
        "toolName": "codemode",
    })
    _record_composition_event(sid, "turn-c8", {
        "type": "tool_execution_start", "toolCallId": "call_cm/1",
        "toolName": "webgis_execute",
        "args": {"toolName": READ_TOOL, "arguments": {}},
    })
    tracker = peek_tracker(sid)
    assert tracker is not None
    node = tracker._nodes["call_cm/1"]
    assert node.name == READ_TOOL          # 代理解析后的真实身份
    assert not node.provisional
    # 无 args 的代理 start：跳过注册（不产生误判节点）。
    _record_composition_event(sid, "turn-c8", {
        "type": "tool_execution_start", "toolCallId": "call_cm/2",
        "toolName": "webgis_execute",
    })
    assert "call_cm/2" not in tracker._nodes


@pytest.mark.asyncio
async def test_schema_gate_reject_completes_node(registry):
    """R1 P3-6：admission 放行后被输入闸拒绝 → 节点落 failed，不悬挂 running。"""
    def _strict(x):
        return {"success": True, "summary": x}

    registry.register(
        STRICT_TOOL, "strict", _strict,
        parameters={"type": "object", "properties": {"x": {"type": "string"}},
                    "required": ["x"]},
        side_effect="cacheable_read",
    )
    await dispatch_tool(_req("call_comp_t9", READ_TOOL, "sess-c9", "turn-c9"))
    resp = await dispatch_tool(
        _req("call_comp_t9/1", STRICT_TOOL, "sess-c9", "turn-c9", args={})
    )
    assert resp.isError
    tracker = peek_tracker("sess-c9")
    assert tracker is not None
    summary = tracker.summary()
    assert summary["nested_failed"] == 1
    node = tracker._nodes["call_comp_t9/1"]
    assert node.status == "failed"


def test_event_pump_normalizes_legacy_aliases():
    """R2 P3-2：事件泵对代理内层名应用与 HTTP 回调同款别名归一。"""
    from app.agent_pi_bridge import _resolve_event_tool_name

    assert _resolve_event_tool_name({
        "toolName": "webgis_execute",
        "args": {"toolName": "get_state"},
    }) == "webgis_state_get"
    assert _resolve_event_tool_name({
        "toolName": "webgis_execute",
        "args": {},
    }) == ""
    assert _resolve_event_tool_name({"toolName": "spatial_stats"}) == "spatial_stats"
