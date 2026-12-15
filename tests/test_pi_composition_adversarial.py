"""组合执行对抗面（GOAL-20261201-01 WP10）。

安全断言（全部确定性、离线）：
- 跨会话隔离：会话 B 伪造会话 A 的父 id → 顶层（tracker 按会话分树）；
- 深度/children 预算 env 越权 → 夹回硬上限（不允许放宽/关闭）；
- 拒绝洪水不产生节点（tracker 内存有界）；summary 计数诚实；
- 畸形 toolCallId（路径穿越 / 超长 / 非数字段 / 空）不崩溃、不误判父子；
- 未知工具/tier3 在组合层之前由既有闸拒绝（顺序不变）。
"""
from __future__ import annotations

import pytest

from app.agent_pi_bridge import (
    PiToolRequest,
    dispatch_tool,
    set_tool_registry,
)
from app.services.chat.pi_composition import (
    CompositionBudget,
    CompositionTracker,
    parse_parent_id,
    peek_tracker,
    pop_tracker,
)
from app.services.chat.pi_composition.tracker import (
    _HARD_MAX_CHILDREN,
    _HARD_MAX_DEPTH,
    _HARD_MAX_OUTPUT_BYTES,
    _HARD_MAX_WALL_S,
    REJECT_CHILDREN,
    REJECT_MUTATING_NESTED,
)
from app.tools.registry import ToolRegistry

READ = "adv_read"
MUTATE = "adv_mutate"


@pytest.fixture()
def registry():
    reg = ToolRegistry()
    hits = {"read": 0, "mutate": 0}

    def read_tool(**_kwargs):
        hits["read"] += 1
        return {"success": True, "summary": "ok"}

    def mutate_tool(**_kwargs):
        hits["mutate"] += 1
        return {"success": True, "summary": "ok"}

    reg.register(READ, "read", read_tool,
                 parameters={"type": "object", "properties": {}},
                 side_effect="cacheable_read")
    reg.register(MUTATE, "mutate", mutate_tool,
                 parameters={"type": "object", "properties": {}},
                 side_effect="state_mutation")
    set_tool_registry(reg)
    reg._hits = hits  # type: ignore[attr-defined]
    yield reg
    for sid in ("adv-s1", "adv-s2", "adv-s3", "adv-s4"):
        pop_tracker(sid)


def _req(call_id, name, session, turn="t1", args=None):
    return PiToolRequest(
        toolCallId=call_id, name=name, arguments=args or {},
        sessionId=session, verifiedTurnId=turn,
    )


@pytest.mark.asyncio
async def test_cross_session_parent_is_not_trusted(registry):
    """会话 B 伪造会话 A 的父 id → 顶层（per-session 树；不跨会话认父）。"""
    a = await dispatch_tool(_req("adv_root_a", READ, "adv-s1"))
    assert not a.isError
    b = await dispatch_tool(_req("adv_root_a/1", READ, "adv-s2"))
    assert not b.isError
    comp_b = (b.details or {}).get("resultAbi", {}).get("composition")
    # 会话 B 只有本地 provisional 父占位（无 A 的数据）；嵌套判定 fail-closed。
    assert comp_b == {"depth": 1, "parent_tool_call_id": "adv_root_a"}
    # 会话 A 的树只有自己的顶层节点（叶子 → 无组合证据键）。
    tracker_a = peek_tracker("adv-s1")
    assert "adv_root_a" in tracker_a._nodes
    assert tracker_a.envelope_for("adv_root_a") == {}
    local = peek_tracker("adv-s2")
    assert local._nodes["adv_root_a"].provisional is True
    assert "children" in local.envelope_for("adv_root_a")


def test_budget_env_cannot_widen_or_disable(monkeypatch):
    monkeypatch.setenv("PI_COMPOSITION_MAX_DEPTH", "10000")
    monkeypatch.setenv("PI_COMPOSITION_MAX_CHILDREN", "100000")
    monkeypatch.setenv("PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES", "0")
    monkeypatch.setenv("PI_COMPOSITION_MAX_WALL_S", "0")
    b = CompositionBudget.from_env()
    assert b.max_depth == _HARD_MAX_DEPTH
    assert b.max_children == _HARD_MAX_CHILDREN
    assert b.max_output_bytes == _HARD_MAX_OUTPUT_BYTES
    assert b.max_wall_s == _HARD_MAX_WALL_S


def test_rejection_flood_creates_no_nodes(monkeypatch):
    monkeypatch.setenv("PI_COMPOSITION_MAX_DEPTH", "1")
    tracker = CompositionTracker("adv-flood", "t", CompositionBudget.from_env())
    reg = ToolRegistry()
    reg.register(READ, "read", lambda **_: {"success": True},
                 parameters={"type": "object", "properties": {}},
                 side_effect="cacheable_read")
    tracker.register_call("root", READ, reg)
    tracker.register_call("root/1", READ, reg)
    for i in range(500):
        adm = tracker.register_call(f"root/1/{i}", READ, reg)
        assert not adm.allowed
    summary = tracker.summary()
    assert summary["nested_calls"] == 1  # 拒绝不建节点
    assert summary["nested_rejected"] == 500
    assert summary["incomplete"] is True


@pytest.mark.asyncio
async def test_mutating_flood_rejected_without_execution(registry):
    await dispatch_tool(_req("adv_root_m", READ, "adv-s3"))
    for i in range(50):
        resp = await dispatch_tool(
            _req(f"adv_root_m/{i}", MUTATE, "adv-s3")
        )
        assert resp.isError
        assert resp.details.get("error") == REJECT_MUTATING_NESTED
    assert registry._hits["mutate"] == 0
    summary = peek_tracker("adv-s3").summary()
    assert summary["nested_rejected"] == 50
    assert summary["nested_calls"] == 0


@pytest.mark.asyncio
async def test_malformed_ids_do_not_crash_or_forge_parents(registry):
    weird_ids = [
        "../../etc/passwd/1", "call_x/../../y/2", "a//1", "a/1/", "/1",
        "x" * 400 + "/1", "call_x/01", "call_x/1/2/3/4/5/6/7/8/9/10",
    ]
    for i, cid in enumerate(weird_ids):
        resp = await dispatch_tool(_req(cid, READ, "adv-s4", turn=f"t-{i}"))
        # 不崩溃；嵌套 id 语义 fail-closed：depth == '/' 数；超深链被预算拒绝。
        assert resp is not None
        comp = (resp.details or {}).get("resultAbi", {}).get("composition")
        expected = cid.count("/") if parse_parent_id(cid) is not None else 0
        if comp is not None:
            # vendor 正则命中 → depth == '/' 数；未命中（如尾部斜杠）→ 顶层叶子
            # （无组合键或 depth 0）。
            assert comp.get("depth") == expected, cid
            assert comp["depth"] <= 8, cid
        else:
            # 顶层叶子（depth 0）不产生组合键；超深链 → typed 深度拒绝。
            assert expected == 0 or (
                resp.isError
                and resp.details.get("error") == "COMPOSITION_DEPTH_EXCEEDED"
            ), cid
    # 极端深度链：父不存在 → 顶层；预算不因怪异 id 失效。
    assert parse_parent_id("x" * 400 + "/1") == "x" * 400


@pytest.mark.asyncio
async def test_unknown_and_tier3_rejected_before_composition(registry):
    """既有闸序优先：unknown / tier3 的拒绝码保持不变（组合不改变它们）。

    契约事实（与未加组合前一致）：tier-3 工具不在注册面
    （registered_surface_names 排除 tier>=3）→ 裸名分类先以
    ``native_surface_reject`` 拒绝；bridge 的 TIER3_CONFIRMATION_REQUIRED
    分支只对能通过分类的名字生效。两码都是既有语义 —— 组合层绝不放宽。
    """
    from app.tools.registry import ToolRegistry as _TR

    reg = _TR()
    reg.register(READ, "read", lambda **_: {"success": True},
                 parameters={"type": "object", "properties": {}},
                 side_effect="cacheable_read")
    reg.register("adv_tier3", "t3", lambda **_: {"success": True},
                 parameters={"type": "object", "properties": {}},
                 tier=3, side_effect="destructive")
    set_tool_registry(reg)
    pop_tracker("adv-s5")
    try:
        unknown = await dispatch_tool(_req("adv-s5-unknown", "no_such_adv_tool", "adv-s5"))
        assert unknown.isError
        assert "list_available_tools" in unknown.content[0]["text"]
        assert unknown.details.get("error") == "native_surface_reject"

        await dispatch_tool(_req("adv_s5_root", READ, "adv-s5"))
        t3 = await dispatch_tool(_req("adv_s5_root/1", "adv_tier3", "adv-s5"))
        assert t3.isError
        # 面外（tier-3 不在注册面）→ 裸名拒绝；不因嵌套而进入 dispatch。
        assert t3.details.get("error") == "native_surface_reject"
    finally:
        pop_tracker("adv-s5")


def test_tracker_node_cap_bounded():
    """节点上限：即使预算被 env 放宽，_MAX_NODES 仍封顶（内存有界）。"""
    from app.services.chat.pi_composition import tracker as tracker_mod
    from app.services.chat.pi_composition.tracker import REJECT_NODE_CAP

    reg = ToolRegistry()
    reg.register(READ, "read", lambda **_: {"success": True},
                 parameters={"type": "object", "properties": {}},
                 side_effect="cacheable_read")
    budget = CompositionBudget(
        max_depth=8, max_children=10**6,
        max_output_bytes=10**9, max_wall_s=10**9,
    )
    tracker = CompositionTracker("adv-cap", "t", budget)
    tracker.register_call("root", READ, reg)
    rejected = 0
    for i in range(tracker_mod._MAX_NODES + 50):
        adm = tracker.register_call(f"root/{i}", READ, reg)
        if not adm.allowed:
            rejected += 1
            assert adm.reason_code in (REJECT_NODE_CAP, REJECT_CHILDREN)
    assert rejected >= 50
    assert len(tracker._nodes) <= tracker_mod._MAX_NODES


def test_wall_budget_rejection_tells_the_model_to_stop_composing():
    """墙钟预算耗尽后的拒绝要明说「本轮不能再嵌套」（视觉闭环 QA Case 6：
    旧文案只说 finish the composition，模型接着用 codemode / webgis_execute
    原样重试，三轮空转把回合预算耗尽）。"""
    from types import SimpleNamespace

    from app.agent_pi_bridge import _composition_reject_response

    resp = _composition_reject_response(
        _req("call_w/1", READ, "adv-s1"),
        READ,
        SimpleNamespace(reason_code="COMPOSITION_WALL_BUDGET_EXCEEDED", depth=1, reasons=()),
    )
    text = "".join(part.get("text", "") for part in resp.content)
    assert "until the turn ends" in text
    assert "codemode" in text and "webgis_execute" in text
    assert "top level" in text
    assert resp.isError is True
    assert resp.details["error"] == "COMPOSITION_WALL_BUDGET_EXCEEDED"
