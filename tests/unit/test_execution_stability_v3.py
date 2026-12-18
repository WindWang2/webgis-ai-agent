"""执行稳定性强化测试（ADR-0103 §九）。

- GisProgressTracker：map/workflow 停滞 reason codes（unchanged_map /
  unchanged_workflow）、规划重复（repeated_planning）、失败不推进停滞计数、
  另一维度有进展时停滞窗口重新起算；
- bridge 侧 no_progress hints：details 携带 hints（additive）；
- 子代理递归深度防线：嵌套 spawn 诚实失败。
"""

from app.services.chat.no_progress import GisProgressTracker


def test_unchanged_map_reason_code():
    t = GisProgressTracker(map_stale_threshold=3)
    reasons = []
    for _ in range(3):
        reasons = t.record_call(
            "spatial_aggregate", {"layer": "a"}, "ok", map_epoch="fp1",
        )
    assert reasons == ["unchanged_map:3"]
    # 地图一变 → 计数归零
    reasons = t.record_call("spatial_aggregate", {"layer": "a"}, "ok", map_epoch="fp2")
    assert not any(r.startswith("unchanged_map") for r in reasons)


def test_unchanged_workflow_reason_code():
    t = GisProgressTracker(workflow_stale_threshold=2)
    t.record_call("webgis_map_intent", {"q": "x"}, "ok", workflow_epoch="w1")
    reasons = t.record_call("query_local_poi", {"d": "成都"}, "ok", workflow_epoch="w1")
    assert "unchanged_workflow:2" in reasons


def test_failures_do_not_advance_stale_counters():
    t = GisProgressTracker(map_stale_threshold=2)
    t.record_call("spatial_aggregate", {"layer": "a"}, "ok", map_epoch="fp1")
    t.record_call("spatial_aggregate", {"layer": "a"}, "error", map_epoch="fp1")
    reasons = t.record_call("spatial_aggregate", {"layer": "a"}, "ok", map_epoch="fp1")
    # 只有 2 次 ok → 未达阈值 3...（threshold=2 → streak=2 → 触发）
    assert reasons == ["unchanged_map:2"]


def test_map_progress_resets_the_workflow_stale_window():
    """建层/调样式阶段：地图每次都变、工作流没动 → 不算停滞（QA Case 10 r18）。

    缺陷现场：SessionPlan 能力行要到产品组装才变，建层/调样式的每次成功调用
    都报 unchanged_workflow:N，连报三次把正在制图的回合硬停。
    """
    t = GisProgressTracker(map_stale_threshold=4, workflow_stale_threshold=6)
    t.record_call("webgis_map_intent", {"q": "x"}, "ok", map_epoch="m0", workflow_epoch="w1")
    for i in range(12):
        reasons = t.record_call(
            "update_layer_appearance", {"i": i}, "ok",
            map_epoch=f"m{i + 1}", workflow_epoch="w1",
        )
        assert reasons == []
    assert "workflow_stale=1" in t.diagnose()


def test_workflow_progress_resets_the_map_stale_window():
    """取数/分析阶段：工作流在推进、图层还没落地 → 不算地图停滞。"""
    t = GisProgressTracker(map_stale_threshold=4, workflow_stale_threshold=6)
    t.record_call("webgis_map_intent", {"q": "x"}, "ok", map_epoch="m0", workflow_epoch="w0")
    for i in range(10):
        reasons = t.record_call(
            "query_local_poi", {"step": i}, "ok",
            map_epoch="m0", workflow_epoch=f"w{i + 1}",
        )
        assert reasons == []
    assert "map_stale=1" in t.diagnose()


def test_interleaved_reads_and_mutations_do_not_trip_the_hard_stop():
    """「改一步、看一眼」的节奏不触发硬停；之后两维都静止仍在原阈值处停。"""
    from app.services.chat.no_progress import get_session_progress_tracker
    from app.services.chat.pi_no_progress import (
        _gis_no_progress_streaks,
        pi_no_progress_should_stop,
    )

    sid = "np-interleaved"
    _gis_no_progress_streaks.clear()
    tracker = get_session_progress_tracker(sid)

    def call(tool, args, map_epoch):
        hints = tracker.record_call(
            tool, args, "ok", map_epoch=map_epoch, workflow_epoch="w1")
        return hints, pi_no_progress_should_stop(sid, hints)

    call("webgis_map_intent", {"q": "x"}, "m0")
    for i in range(8):
        hints, stop = call("webgis_component_update", {"i": i}, f"m{i + 1}")
        assert (hints, stop) == ([], False)
        hints, stop = call("webgis_cartography_status", {"i": i}, f"m{i + 1}")
        assert (hints, stop) == ([], False)

    # 停滞窗口从最后一次改图起算：地图维第 4、5、6 次静止连报三次 → 硬停。
    static = [call("webgis_cartography_status", {"s": i}, "m8") for i in range(5)]
    assert [stop for _, stop in static] == [False, False, False, False, True]
    assert static[2][0] == ["unchanged_map:4"]
    assert static[4][0] == ["unchanged_map:6", "unchanged_workflow:7"]
    _gis_no_progress_streaks.clear()


def test_successful_read_only_calls_do_not_create_map_or_workflow_stale_hints():
    """只读调用本来就不可能改变 MapSpec/SessionPlan；用「地图没变」
    惩罚状态检查/导出轮询是分类错误。真重复读取仍由 repeated_read
    形态码治理，而不是伪装成 mutation 无进展。"""
    t = GisProgressTracker(map_stale_threshold=4, workflow_stale_threshold=6)
    seen = []
    for i in range(8):
        seen.append(t.record_call(
            "list_generated_files", {"status": "ready", "i": i}, "ok",
            state_epoch=1, map_epoch="m0", workflow_epoch="w0",
            is_read_only=True,
        ))
    assert not any(
        reason.startswith(("unchanged_map", "unchanged_workflow"))
        for reasons in seen for reason in reasons
    )


def test_static_calls_keep_the_original_thresholds():
    """两维从头到尾都不动 = 真打转：阈值与上报次数不变（H03 保护不变）。"""
    t = GisProgressTracker(map_stale_threshold=4, workflow_stale_threshold=6)
    per_call = [t.record_call("list_available_tools", {"q": "x"}, "ok",
                              map_epoch="m0", workflow_epoch="w0")]
    for i in range(1, 8):
        per_call.append(t.record_call("list_available_tools", {"q": i}, "ok",
                                      map_epoch="m0", workflow_epoch="w0"))
    assert per_call[2] == [] and per_call[3] == ["unchanged_map:4"]
    assert per_call[4] == ["unchanged_map:5"]
    assert per_call[5] == ["unchanged_map:6", "unchanged_workflow:6"]


def test_repeated_planning_signature():
    t = GisProgressTracker(planning_repeat_threshold=2)
    assert t.record_planning("plan-sig-1") == []
    reasons = t.record_planning("plan-sig-1")
    assert reasons == ["repeated_planning:2"]
    # 不同签名互不影响
    assert t.record_planning("plan-sig-2") == []


def test_repeated_planning_count_refresh_survives_eviction():
    """已存在签名更新计数时刷新 LRU 位置，不得被随后淘汰删掉。"""
    from app.services.chat.no_progress import _PLANNING_HISTORY_MAX

    t = GisProgressTracker(planning_repeat_threshold=3)
    for i in range(_PLANNING_HISTORY_MAX):
        t.record_planning(f"sig-{i}")
    assert t.record_planning("sig-0") == []  # count=2, 且应移到 LRU 尾部
    for i in range(_PLANNING_HISTORY_MAX, _PLANNING_HISTORY_MAX + 4):
        t.record_planning(f"sig-{i}")  # 触发淘汰
    assert t.record_planning("sig-0") == ["repeated_planning:3"]


def test_exact_repeat_failure_still_works():
    t = GisProgressTracker()
    t.record_call("buffer", {"d": 1}, "error")
    reasons = t.record_call("buffer", {"d": 1}, "error")
    assert "exact_repeat_failure" in reasons


def test_diagnose_summary_bounded():
    t = GisProgressTracker(map_stale_threshold=1)
    t.record_call("spatial_aggregate", {}, "ok", map_epoch="fp")
    t.record_call("spatial_aggregate", {}, "ok", map_epoch="fp")
    assert "map_stale=" in t.diagnose()


async def test_bridge_no_progress_hints_in_details():
    """dispatch_tool 的 details 在停滞达阈值时携带 no_progress_hints。"""
    # 直接测 _record_gis_progress（bridge 的集成函数）：只验 reason 透传路径
    from app.agent_pi_bridge import _record_gis_progress
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry
    from app.agent_pi_bridge import set_tool_registry

    reg = ToolRegistry()
    init_tools(reg)
    set_tool_registry(reg)

    session = "test-np-session"
    # 同 mapspec 指纹连续成功（读 map epoch 的 session 无 mapspec → epoch 空
    # → 该维度不参与）——此处只验证函数路径可用且不抛
    hints = await _record_gis_progress(
        session, "spatial_aggregate", {"layer_id": "x"}, outcome="ok"
    )
    assert isinstance(hints, list)


def test_pi_no_progress_hard_stop_at_chat_engine_threshold(monkeypatch):
    """H03 (#1384): consecutive no_progress_hints trip at LLM_NO_PROGRESS_THRESHOLD."""
    monkeypatch.setenv("LLM_NO_PROGRESS_THRESHOLD", "2")
    from app.services.chat.pi_no_progress import (
        _gis_no_progress_streaks,
        pi_no_progress_should_stop,
        pi_no_progress_threshold,
    )

    _gis_no_progress_streaks.clear()
    sid = "np-hard-stop"
    assert pi_no_progress_threshold() == 2
    assert pi_no_progress_should_stop(sid, []) is False
    assert pi_no_progress_should_stop(sid, ["unchanged_map:4"]) is False
    assert pi_no_progress_should_stop(sid, ["unchanged_map:5"]) is True
    assert pi_no_progress_should_stop(sid, []) is False
    assert pi_no_progress_should_stop(sid, ["exact_repeat_failure"]) is False
    _gis_no_progress_streaks.clear()


def test_pi_no_progress_hard_stop_cancels_active_turn_token():
    """H03: hard-stop cancels the in-flight turn token (breaks the Pi turn)."""
    from app.agent_pi_bridge import (
        _ActiveTurnEntry,
        _active_turns,
        _hard_stop_pi_turn_for_no_progress,
    )
    from app.lib.cancellation import CancellationToken

    token = CancellationToken(job_id="turn-np")
    _active_turns["sess-np"] = _ActiveTurnEntry(
        session_id="sess-np", turn_id="turn-np", token=token, bridge=None,
    )
    try:
        _hard_stop_pi_turn_for_no_progress("sess-np")
        assert token.cancelled
        assert token.reason == "no_progress"
    finally:
        _active_turns.pop("sess-np", None)


async def test_subagent_recursion_depth_guard():
    from app.agent_pi_bridge import set_tool_registry
    from app.services.subagent import SubagentDispatcher, _subagent_depth
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    set_tool_registry(reg)

    dispatcher = SubagentDispatcher(reg, parent_session_id="s-rec")
    token = _subagent_depth.set(2)
    try:
        result = await dispatcher.run(task="嵌套递归测试", max_rounds=1)
    finally:
        _subagent_depth.reset(token)
    assert result.success is False
    assert "recursion depth" in (result.error or "")


def test_subagent_depth_contextvar_default():
    from app.services.subagent import _subagent_depth

    assert _subagent_depth.get(0) == 0
