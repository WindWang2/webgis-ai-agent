"""workflow_compiler.from_session 纯函数用例（ADR-0317）。

覆盖验收矩阵 ①②③④⑤⑧ + 估验 fail-open / 命名输入参数投影。
全部不碰 DB：journal 事件与 args 索引均为内存构造。
"""
from __future__ import annotations

import pytest

from app.services.workflow_compiler.from_session import (
    CompiledCall,
    EmptyTraceError,
    build_steps,
    compile_fingerprint,
    dedupe_consecutive,
    estimate_payload,
    extract_successful_calls,
)


def _ev(kind, call_id, tool, ref="", turn="t1", capabilities=None):
    return {
        "kind": kind,
        "causal_id": call_id,
        "turn_id": turn,
        "detail": {"tool": tool, "ref": ref, "capabilities": capabilities or []},
    }


def _args_index(*pairs):
    return {call_id: dict(args) for call_id, args in pairs}


def _trace(events, args=None, turn_ids=None):
    return extract_successful_calls(
        events, turn_ids=turn_ids, args_by_call_id=args or {})


def test_two_step_chain_produces_single_dependency_edge():
    """① 第二步消费第一步输出 → 恰好 1 条依赖边 + 输入绑定。"""
    events = [
        _ev("tool_started", "c1", "t_a"),
        _ev("tool_succeeded", "c1", "t_a", ref="ref:data-1"),
        _ev("tool_started", "c2", "t_b"),
        _ev("tool_succeeded", "c2", "t_b"),
    ]
    args = _args_index(("c1", {"source": "raw"}), ("c2", {"geojson": "ref:data-1"}))
    steps, _inputs, warnings = build_steps(_trace(events, args))
    assert [s.step_id for s in steps] == ["step_1", "step_2"]
    assert steps[1].dependencies == ["step_1"]
    assert steps[1].input_bindings == {"geojson": "step_1.output"}
    assert steps[0].dependencies == []
    assert not [w for w in warnings if w["code"] == "unbound_ref"]


def test_unrelated_steps_have_no_fake_edges():
    """② 三步互无 ref 关系 → 无伪边，保持调用顺序独立节点。"""
    events = [
        _ev("tool_succeeded", "c1", "t_a"),
        _ev("tool_succeeded", "c2", "t_b"),
        _ev("tool_succeeded", "c3", "t_c"),
    ]
    args = _args_index(
        ("c1", {"path": "/data/a.gpkg"}),
        ("c2", {"buffer": 500}),
        ("c3", {"format": "geojson"}),
    )
    steps, _inputs, _warnings = build_steps(_trace(events, args))
    assert len(steps) == 3
    for step in steps:
        assert step.dependencies == []
        assert step.input_bindings == {}


def test_failed_and_cancelled_calls_are_excluded():
    """③ 失败 / 取消（tool_failed/tool_late/tool_started 未终态）不进配方。"""
    events = [
        _ev("tool_started", "c1", "t_a"),
        _ev("tool_failed", "c1", "t_a"),
        _ev("tool_started", "c2", "t_b"),
        _ev("tool_late", "c2", "t_b"),
        _ev("tool_started", "c3", "t_c"),
        _ev("tool_succeeded", "c3", "t_c", ref="ref:data-3"),
    ]
    trace = _trace(events)
    assert [c.tool_name for c in trace.calls] == ["t_c"]
    assert trace.calls[0].produced_ref == "ref:data-3"


def test_consecutive_identical_calls_merge():
    """④ 同工具同参数连续重复 → 合并为一 + dedup warning；非连续保留。"""
    calls = [
        CompiledCall(tool_name="t_a", tool_call_id="c1", turn_id="t1", args={"n": 1}),
        CompiledCall(tool_name="t_a", tool_call_id="c2", turn_id="t1", args={"n": 1}),
        CompiledCall(tool_name="t_b", tool_call_id="c3", turn_id="t1", args={"n": 1}),
        CompiledCall(tool_name="t_a", tool_call_id="c4", turn_id="t2", args={"n": 1}),
    ]
    merged, warnings = dedupe_consecutive(calls)
    assert [c.tool_call_id for c in merged] == ["c1", "c3", "c4"]
    assert [w["code"] for w in warnings] == ["deduped_repeat"]


def test_ref_binds_to_upstream_and_literals_are_kept():
    """⑤ ref: 参数 → 输入绑定；字面参数保留；找不到上游 → 字面 + warning。"""
    events = [
        _ev("tool_succeeded", "c1", "t_load", ref="ref:geojson-9"),
        _ev("tool_succeeded", "c2", "t_buffer"),
        _ev("tool_succeeded", "c3", "t_export"),
    ]
    args = _args_index(
        ("c1", {"path": "/data/x.gpkg"}),
        ("c2", {"geojson": "ref:geojson-9", "distance": 500}),
        ("c3", {"geojson": "ref:ghost-ref", "format": "geojson"}),
    )
    steps, _inputs, warnings = build_steps(_trace(events, args))
    assert steps[1].input_bindings == {"geojson": "step_1.output"}
    assert steps[1].dependencies == ["step_1"]
    assert steps[1].args_template == {"distance": 500}
    assert steps[2].input_bindings == {}
    assert steps[2].args_template["geojson"] == "ref:ghost-ref"
    unbound = [w for w in warnings if w["code"] == "unbound_ref"]
    assert len(unbound) == 1 and unbound[0]["step_id"] == "step_3"


def test_user_text_becomes_named_input_with_literal_default():
    """用户原文 → inputs_schema.properties 命名参数；args_template 字面保留。"""
    events = [_ev("tool_succeeded", "c1", "t_query")]
    args = _args_index(("c1", {"question": "海淀区 2024 年人口密度分布如何"}))
    steps, inputs_schema, _warnings = build_steps(_trace(events, args))
    assert steps[0].args_template["question"] == "海淀区 2024 年人口密度分布如何"
    prop = inputs_schema["properties"]["question"]
    assert prop["type"] == "string"
    assert prop["default"] == "海淀区 2024 年人口密度分布如何"
    assert prop["step_id"] == "step_1"


def test_session_bound_keys_are_dropped():
    """会话绑定键（bound_ref/status/...）不进配方（workflow_promotion 同纪律）。"""
    events = [_ev("tool_succeeded", "c1", "t_a")]
    args = _args_index(
        ("c1", {"bound_ref": "ref:x", "status": "done",
                "resolved_tool": "t_a", "resolved_algorithm": "al",
                "keep": 1}))
    steps, _inputs, _warnings = build_steps(_trace(events, args))
    assert steps[0].args_template == {"keep": 1}


def test_turn_filter_restricts_sequence():
    """turn_ids 过滤：只编译指定 turn 的成功调用。"""
    events = [
        _ev("tool_succeeded", "c1", "t_a", turn="t1"),
        _ev("tool_succeeded", "c2", "t_b", turn="t2"),
    ]
    trace = _trace(events, turn_ids=["t2"])
    assert [c.tool_name for c in trace.calls] == ["t_b"]


def test_empty_trace_raises():
    events = [_ev("tool_failed", "c1", "t_a")]
    with pytest.raises(EmptyTraceError):
        _trace(events)


def test_compile_fingerprint_is_idempotent():
    """⑧ 同一会话两次编译 → 步骤指纹一致（不含时间戳字段）。"""
    events = [
        _ev("tool_started", "c1", "t_load"),
        _ev("tool_succeeded", "c1", "t_load", ref="ref:geojson-1", turn="t1"),
        _ev("tool_started", "c2", "t_buffer"),
        _ev("tool_succeeded", "c2", "t_buffer", turn="t1"),
    ]
    args = _args_index(
        ("c1", {"path": "/data/x.gpkg", "note": "底图数据"}),
        ("c2", {"geojson": "ref:geojson-1", "distance": 500}),
    )
    steps_a, _i, _w = build_steps(_trace(events, args))
    steps_b, _i2, _w2 = build_steps(_trace(list(events), dict(args)))
    fp_a = compile_fingerprint(steps_a)
    fp_b = compile_fingerprint(steps_b)
    assert fp_a == fp_b
    # 参数不同 → 指纹必不同（排除恒等哈希的侥幸）。
    args2 = _args_index(
        ("c1", {"path": "/data/x.gpkg", "note": "底图数据"}),
        ("c2", {"geojson": "ref:geojson-1", "distance": 800}),
    )
    steps_c, _i3, _w3 = build_steps(_trace(events, args2))
    assert compile_fingerprint(steps_c) != fp_a


def test_estimate_payload_fail_open_and_violations_passthrough():
    """⑦ 估验异常 fail-open（estimate_failed warning + mode off 兜底）。"""
    import app.services.workflow_runtime.plan_feasibility as pf

    events = [
        _ev("tool_succeeded", "c1", "t_a"),
        _ev("tool_succeeded", "c2", "t_b"),
    ]
    args = _args_index(("c1", {"p": 1}), ("c2", {"q": 2}))
    steps, _i, _w = build_steps(_trace(events, args))

    estimate, warnings = estimate_payload(steps)
    assert len(estimate["nodes"]) == 2
    assert estimate["admission"]["violations"] == []
    assert not [w for w in warnings if w["code"] == "estimate_failed"]

    # 依赖边进 DAG：显式 limits + observe 模式走全量聚合 → node_count==2。
    chained = _trace([
        _ev("tool_succeeded", "c1", "t_a", ref="ref:r1"),
        _ev("tool_succeeded", "c2", "t_b"),
    ], _args_index(("c1", {}), ("c2", {"g": "ref:r1"})))
    chain_steps, _ic, _wc = build_steps(chained)
    import app.services.workflow_runtime.plan_feasibility as pf_mod
    from app.services.governor.contract import Dimension

    original_mode = pf_mod.plan_admission_mode
    pf_mod.plan_admission_mode = lambda: "observe"
    try:
        estimate_chain, _wchain = estimate_payload(
            chain_steps, limits={Dimension.WALL_TIME_S: 3600.0})
    finally:
        pf_mod.plan_admission_mode = original_mode
    assert estimate_chain["admission"]["node_count"] == 2

    # evaluate_plan 抛错 → fail-open：admission 兜底 + 结构化 warning。
    original = pf.evaluate_plan

    def _boom(*a, **k):
        raise RuntimeError("governor unavailable")

    pf.evaluate_plan = _boom
    try:
        est_fail, warn_fail = estimate_payload(steps)
    finally:
        pf.evaluate_plan = original
    assert est_fail["admission"]["mode"] == "off"
    codes = [w["code"] for w in warn_fail]
    assert "estimate_failed" in codes


def test_estimate_admission_violations_are_structured():
    """⑦b evaluate_plan 返回 violations → 逐条结构化进入 estimate.admission。"""
    from app.services.workflow_runtime.plan_feasibility import PlanFeasibility

    import app.services.workflow_runtime.plan_feasibility as pf

    events = [_ev("tool_succeeded", "c1", "t_a")]
    steps, _i, _w = build_steps(_trace(events, _args_index(("c1", {"p": 1}))))

    fake = PlanFeasibility(
        mode="enforce",
        violations=["memory budget exceeded at step_1"],
        limits={"memory_bytes": 1.0},
        node_count=1,
        parallel_waves=0,
        truncated=False,
        aggregate_summary={"critical_path": ["step_1"]},
    )
    pf_evaluate = pf.evaluate_plan
    pf.evaluate_plan = lambda *a, **k: fake
    try:
        # estimate_payload 在函数体内 import evaluate_plan → 模块属性生效。
        estimate, warnings = estimate_payload(steps)
    finally:
        pf.evaluate_plan = pf_evaluate
    assert estimate["admission"]["violations"] == [
        "memory budget exceeded at step_1"]
    assert estimate["admission"]["mode"] == "enforce"
    assert estimate["admission"]["critical_path"] == ["step_1"]
    assert not [w for w in warnings if w["code"] == "estimate_failed"]


def test_missing_args_degrade_with_warning():
    """无参数记录的调用降级为空 args + missing_args warning。"""
    events = [_ev("tool_succeeded", "c1", "t_a")]
    trace = extract_successful_calls(events, args_by_call_id={})
    assert trace.calls[0].args == {}
    assert [w["code"] for w in trace.warnings] == ["missing_args"]
