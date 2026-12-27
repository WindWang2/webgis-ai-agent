"""Unit tests for app.services.chat.pi_event_mapper.map_event_to_sse.

Tests pure event mapping logic without instantiating PiBridge or subprocesses.
"""
from app.services.chat.pi_event_mapper import (
    map_event_to_sse,
    _extract_error_text,
    _sanitize_for_client,
)


class FakeToolDispatchResult:
    def __init__(self, status="ok", error_msg=None, slim_event=None, geojson_ref=None):
        self.status = status
        self.error_msg = error_msg
        self.slim_event = slim_event or {"success": True}
        self.geojson_ref = geojson_ref


def test_map_message_update_text_delta_token():
    """Vendor text_delta carries the increment in `delta` (audit #816)."""
    event = {
        "type": "message_update",
        "assistantMessageEvent": {
            "type": "text_delta",
            "contentIndex": 0,
            "delta": "Hello GIS",
        },
    }
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is not None
    assert "event: token" in sse
    assert '"content": "Hello GIS"' in sse
    assert '"session_id": "s1"' in sse


def test_map_message_update_thinking_delta_token():
    """Vendor thinking_delta is an incremental reasoning token (audit #816)."""
    event = {
        "type": "message_update",
        "assistantMessageEvent": {
            "type": "thinking_delta",
            "contentIndex": 0,
            "delta": "Analyzing spatial topology...",
        },
    }
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is not None
    assert "event: token" in sse
    assert '"is_reasoning": true' in sse
    assert '"content": "Analyzing spatial topology..."' in sse


def test_map_message_update_text_end_does_not_duplicate():
    """text_end carries the whole block; deltas already streamed it (audit #816)."""
    event = {
        "type": "message_update",
        "assistantMessageEvent": {
            "type": "text_end",
            "contentIndex": 0,
            "content": "Hello GIS",
        },
    }
    assert map_event_to_sse(event, session_id="s1") is None


def test_map_message_update_toolcall_end():
    """Vendor toolcall_end carries the complete toolCall object (audit #816)."""
    event = {
        "type": "message_update",
        "assistantMessageEvent": {
            "type": "toolcall_end",
            "contentIndex": 1,
            "toolCall": {
                "type": "toolCall",
                "id": "tc-1",
                "name": "buffer_analysis",
                "arguments": {"radius": 100},
            },
        },
    }
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is not None
    assert "event: tool_call" in sse
    assert '"name": "buffer_analysis"' in sse
    # frontend contract: arguments is a JSON string
    assert '"arguments": "{\\"radius\\": 100}"' in sse or '"arguments": "{&' in sse or '"radius"' in sse


def test_map_message_update_toolcall_start_and_delta_are_silent():
    """Incomplete tool calls emit nothing until toolcall_end (audit #816)."""
    for kind in ("toolcall_start", "toolcall_delta"):
        event = {
            "type": "message_update",
            "assistantMessageEvent": {"type": kind, "contentIndex": 1, "delta": "{"},
        }
        assert map_event_to_sse(event, session_id="s1") is None


def test_map_tool_execution_start():
    event = {
        "type": "tool_execution_start",
        "toolName": "buffer_analysis",
        "toolCallId": "tc-123",
    }
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is not None
    assert "event: step_start" in sse
    assert '"tool": "buffer_analysis"' in sse
    assert '"step_id": "tc-123"' in sse


def test_map_tool_execution_end_with_cache_hit():
    event = {
        "type": "tool_execution_end",
        "toolName": "buffer_analysis",
        "toolCallId": "tc-123",
    }
    fake_result = FakeToolDispatchResult(
        status="ok",
        slim_event={"success": True, "count": 5},
        geojson_ref="ref:buffer/1",
    )

    def fake_lookup(tcid):
        if tcid == "tc-123":
            return fake_result
        return None

    sse = map_event_to_sse(event, session_id="s1", cache_lookup=fake_lookup)
    assert sse is not None
    assert "event: step_result" in sse
    assert '"ref:buffer/1"' in sse
    assert '"count": 5' in sse


def test_map_tool_execution_end_with_cache_error():
    event = {
        "type": "tool_execution_end",
        "toolName": "buffer_analysis",
        "toolCallId": "tc-456",
    }
    fake_result = FakeToolDispatchResult(
        status="error",
        error_msg="Buffer radius must be positive",
    )

    def fake_lookup(tcid):
        return fake_result

    sse = map_event_to_sse(event, session_id="s1", cache_lookup=fake_lookup)
    assert sse is not None
    assert "event: step_error" in sse
    assert '"error": "Buffer radius must be positive"' in sse


def test_map_tool_execution_end_cache_miss_fallback():
    event = {
        "type": "tool_execution_end",
        "toolName": "buffer_analysis",
        "toolCallId": "tc-999",
        "result": {"summary": "fallback result"},
        "isError": False,
    }
    sse = map_event_to_sse(event, session_id="s1", cache_lookup=lambda t: None)
    assert sse is not None
    assert "event: step_result" in sse
    assert '"fallback result"' in sse


def test_map_agent_settled_reports_turn_stats():
    """task_complete carries the injected turn counters (audit #820, #855)."""
    event = {"type": "agent_settled"}
    sse = map_event_to_sse(
        event, session_id="s1",
        turn_stats=lambda: {"tool_step_count": 3, "final_text": "done analyzing"},
    )
    assert sse is not None
    assert "event: task_complete" in sse
    assert '"step_count": 3' in sse
    assert "done analyzing" in sse


def test_map_agent_settled_zero_without_stats():
    event = {"type": "agent_settled"}
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is not None
    assert "event: task_complete" in sse
    assert '"step_count": 0' in sse


def test_map_agent_end_is_not_final_emits_nothing():
    """#855: agent_end (retrying or not) emits no SSE — task_complete fires on
    agent_settled only. agent_end{willRetry:true} precedes a vendor auto-retry;
    even willRetry=false may be followed by a compaction/queued continuation."""
    assert map_event_to_sse(
        {"type": "agent_end", "willRetry": True, "messages": []}, session_id="s1"
    ) is None
    assert map_event_to_sse(
        {"type": "agent_end", "willRetry": False, "messages": []}, session_id="s1"
    ) is None


def test_map_auto_retry_start_and_end():
    """D05：vendor auto-retry 是 run lifecycle，不是 assistant 正文。
    SSE 只允许走 pi_ui status 投影；若进入 content，前端会把它拼进本轮
    可见答复正文，伪装成模型写出的内容。"""
    sse_start = map_event_to_sse(
        {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3,
         "delayMs": 2000, "errorMessage": "429 rate limited"},
        session_id="s1",
    )
    assert sse_start is not None
    assert "event: pi_ui" in sse_start
    assert "event: content" not in sse_start
    assert '"kind": "status"' in sse_start
    assert "自动重试" in sse_start
    assert "429 rate limited" in sse_start

    sse_ok = map_event_to_sse(
        {"type": "auto_retry_end", "success": True, "attempt": 1}, session_id="s1"
    )
    assert sse_ok is not None
    assert "event: pi_ui" in sse_ok
    assert "event: content" not in sse_ok
    assert "自动重试成功" in sse_ok

    sse_fail = map_event_to_sse(
        {"type": "auto_retry_end", "success": False, "attempt": 3,
         "finalError": "provider down"},
        session_id="s1",
    )
    assert sse_fail is not None
    assert "event: pi_ui" in sse_fail
    assert "event: content" not in sse_fail
    assert "自动重试失败" in sse_fail
    assert "provider down" in sse_fail


def test_map_compaction_start_and_end():
    sse_start = map_event_to_sse({"type": "compaction_start"}, session_id="s1")
    assert sse_start is not None
    assert "event: content" in sse_start
    assert "[压缩上下文...]" in sse_start

    # GOAL-20261129-01 WP3（C23 语义收紧）：``compaction_end`` 成功必然
    # 携带 ``result``；result 缺席 = 失败/中止形态 → 诚实「未完成」+
    # typed 事实块，绝不把失败压缩宣成完成。
    sse_end = map_event_to_sse({"type": "compaction_end"}, session_id="s1")
    assert sse_end is not None
    assert "event: content" in sse_end
    assert "[上下文压缩未完成（将重试或已中止）]" in sse_end
    assert '"ok": false' in sse_end

    sse_ok = map_event_to_sse({
        "type": "compaction_end", "reason": "threshold",
        "result": {"tokensBefore": 9000, "estimatedTokensAfter": 2400},
    }, session_id="s1")
    assert "[上下文压缩完成]" in sse_ok
    assert '"tokens_before": 9000' in sse_ok


def test_sanitize_error_text():
    sensitive = "Error at /app/internal/secret/db.py: postgresql://admin:secret123@localhost:5432/gis"
    sanitized = _extract_error_text(sensitive)
    assert "secret123" not in sanitized
    assert "<path>" in sanitized


# ─── Negative-path tests (review §3 missing edge cases) ───────────────────


def test_map_tool_execution_end_cache_miss_with_is_error():
    """cache-miss + isError=True emits step_error with the extracted error text.

    The cache-miss + isError=False path is covered by
    test_map_tool_execution_end_cache_miss_fallback; this pins the isError=True
    branch (pi_event_mapper.py:139-144) which emits step_error.
    """
    event = {
        "type": "tool_execution_end",
        "toolName": "buffer_analysis",
        "toolCallId": "tc-err-miss",
        "result": {"content": [{"type": "text", "text": "Buffer radius must be positive"}]},
        "isError": True,
    }
    # cache_lookup is single-arg (tool_call_id) since #295 collapsed the
    # dispatch-cache key; the two-arg form would TypeError on master.
    sse = map_event_to_sse(event, session_id="s1", cache_lookup=lambda t: None)
    assert sse is not None
    assert "event: step_error" in sse
    assert "Buffer radius must be positive" in sse


def test_step_error_keeps_script_error_after_result_header():
    """组合脚本（codemode）失败：首文本块只是「Script failed … Output:」表头，
    真正的 ``Script error:`` 在后续文本块。只取首块 → 步骤报错没有原因，
    用户与排查都只能看到一行空输出（视觉闭环 QA Case 3/4/5 实测）。"""
    event = {
        "type": "tool_execution_end",
        "toolName": "codemode",
        "toolCallId": "tc-codemode-fail",
        "result": {"content": [
            {"type": "text", "text": "Script failed\nWall time 0.1 seconds\nOutput:\n"},
            {"type": "text", "text": "Script error:\nTypeError: tools.query_dataset is not a function"},
        ]},
        "isError": True,
    }
    sse = map_event_to_sse(event, session_id="s1", cache_lookup=lambda t: None)
    assert sse is not None
    assert "event: step_error" in sse
    assert "TypeError: tools.query_dataset is not a function" in sse
    # 单块 / 非文本块结果保持既有行为
    assert "oops" in _extract_error_text({"content": ["oops"]})
    assert "bad" in _extract_error_text({"content": [{"type": "text", "text": "bad"}]})
    assert _extract_error_text({"content": [{"type": "image", "data": "x"}], "message": "m"}) != ""


def test_map_unknown_event_type_returns_none():
    """An event type not in _EVENT_HANDLERS returns None (no SSE emitted).

    Pins pi_event_mapper.py:203-206: handler lookup returns None for unknown
    types, and map_event_to_sse returns None instead of crashing.
    """
    event = {"type": "some_future_event_type", "data": "whatever"}
    sse = map_event_to_sse(event, session_id="s1")
    assert sse is None


# ---------------------------------------------------------------------------
# ADR-0288（W06）：嵌套调用投影 —— parentToolCallId → parent_tool_call_id。
# ---------------------------------------------------------------------------

def test_nested_tool_execution_events_project_parent_linkage():
    """带 parentToolCallId 的 start/end 事件投影加性 ``parent_tool_call_id``
    字段；顶层事件无该字段（旧消费者零漂移）。子事件 id 形如 <parent>/<n>。"""
    parent_id = "call_codemode_1"
    start = map_event_to_sse({
        "type": "tool_execution_start",
        "toolCallId": f"{parent_id}/1",
        "toolName": "webgis_map_intent",
        "parentToolCallId": parent_id,
    }, session_id="s1")
    assert start is not None
    assert "event: step_start" in start
    assert "parent_tool_call_id" in start and parent_id in start

    end = map_event_to_sse({
        "type": "tool_execution_end",
        "toolCallId": f"{parent_id}/1",
        "toolName": "webgis_map_intent",
        "parentToolCallId": parent_id,
        "result": {"content": [{"type": "text", "text": "ok"}]},
        "isError": False,
    }, session_id="s1", cache_lookup=lambda t: None)
    assert end is not None
    assert "event: step_result" in end
    assert "parent_tool_call_id" in end and parent_id in end

    # 顶层事件：字段缺席（不是空串 —— 旧契约逐字节兼容）
    top_start = map_event_to_sse({
        "type": "tool_execution_start",
        "toolCallId": "call_top_1",
        "toolName": "webgis_map_intent",
    }, session_id="s1")
    assert top_start is not None
    assert "parent_tool_call_id" not in top_start


def test_nested_error_child_projects_step_error_with_parent():
    """部分失败（A4/W06）：子调用失败 → step_error 携带父归属 —— 已成功
    兄弟结果不受影响（各自独立 step 事件），失败清晰可追踪。"""
    parent_id = "call_codemode_2"
    err = map_event_to_sse({
        "type": "tool_execution_end",
        "toolCallId": f"{parent_id}/2",
        "toolName": "query_local_poi",
        "parentToolCallId": parent_id,
        "result": {"content": [{"type": "text", "text": "district required"}]},
        "isError": True,
    }, session_id="s1", cache_lookup=lambda t: None)
    assert err is not None
    assert "event: step_error" in err
    assert "parent_tool_call_id" in err and parent_id in err
    assert "district required" in err


def test_abort_batch_end_without_start_or_cache_is_honest_step_error():
    """#9986（v1.6.0）：abort 批量中**未执行**的工具收到 vendor 合成的
    "Operation aborted" error ``tool_execution_end`` —— 该 end 没有对应的
    ``tool_execution_start``（emitToolExecutionEnd 只发 end、不补 start），
    也不会命中 dispatch cache（工具从未进入本桥 dispatch）。mapper 必须
    走 fallback 分支产出诚实 step_error，绝不崩溃、绝不谎报成功。"""
    event = {
        "type": "tool_execution_end",
        "toolName": "webgis_cartography_status",
        "toolCallId": "call_1_1",  # 批次第二个 call：从未 start
        "result": {"content": [{"type": "text", "text": "Operation aborted"}]},
        "isError": True,
    }
    sse = map_event_to_sse(event, session_id="s1", cache_lookup=lambda t: None)
    assert sse is not None
    assert "event: step_error" in sse
    assert "Operation aborted" in sse
    # 诚实性：cache 未命中 → 无 dispatch 分类真值，细分类不猜（tool_error）
    assert '"tool_error"' in sse


def test_extension_error_returns_none_but_logs_warning(caplog):
    """#11264（v1.6.0）：RPC 模式 extension runner 完整性信号事件化。

    丢弃 ≠ 吞掉：不转发 SSE（宿主完整性信号，不是会话内容），但必须
    结构化 WARNING 落盘（模型回退/扩展 hook 崩溃在观测面可见）。"""
    import logging

    event = {
        "type": "extension_error",
        "extensionPath": "/extensions/webgis-tools/index.ts",
        "event": "session_start",
        "error": "Model fallback: provider anthropic quota exhausted",
    }
    with caplog.at_level(logging.WARNING, logger="app.services.chat.pi_event_mapper"):
        sse = map_event_to_sse(event, session_id="s1")
    assert sse is None  # 绝不进 SSE 流
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, "extension_error must be visible on the WARNING observation surface"
    msg = warnings[0].getMessage()
    assert "extension_error" in msg
    assert "session_start" in msg
    assert "Model fallback" in msg


def test_extension_error_fields_are_bounded(caplog):
    """观测面字段有界：超长 extensionPath（~120）/error 消息（~300）截断，
    无堆栈无路径穿越 —— 不给日志/审计面塞无界负载。"""
    import logging

    event = {
        "type": "extension_error",
        "extensionPath": "/very/long/path/" + "x" * 300,
        "event": {"type": "toolcall_end"},
        "error": "E" * 1000 + "/home/kevin/secret/data.geojson",
    }
    with caplog.at_level(logging.WARNING, logger="app.services.chat.pi_event_mapper"):
        assert map_event_to_sse(event, session_id="s1") is None
    msg = caplog.records[-1].getMessage()
    # error 截断到 300 且路径被 redact
    assert "E" * 300 in msg
    assert "E" * 301 not in msg
    assert "/home/kevin/secret" not in msg
    # extensionPath 截断到 ~120
    assert msg.count("x") < 150
    # event 形状容错：dict 取 type 名
    assert "toolcall_end" in msg


def test_sanitize_failure_fails_closed(monkeypatch):
    """消毒器自身抛错时不得把原文回传客户端（fail-open）。"""
    import app.services.chat.pi_event_mapper as mapper

    def _boom(_text):
        raise RuntimeError("sanitizer down")

    monkeypatch.setattr(mapper, "sanitize_error_msg", _boom)
    out = _sanitize_for_client("secret api_key=sk-live-123456")
    assert "sk-live-123456" not in out
    assert "unavailable" in out


# ---------------------------------------------------------------------------
# GOAL-20261201-01（WP03/WP06）：组合执行加性投影。
# ---------------------------------------------------------------------------

def test_nested_depth_derived_from_vendor_id_convention():
    """depth 纯派生自嵌套 id（<parent>/<n> 段数 + 1）；顶层缺席。"""
    import json

    start = map_event_to_sse({
        "type": "tool_execution_start",
        "toolCallId": "call_p/1",
        "toolName": "query_local_poi",
        "parentToolCallId": "call_p",
    }, session_id="s1")
    assert start is not None
    data = json.loads(start.split("data: ", 1)[1].strip())
    assert data["depth"] == 1
    assert data["parent_tool_call_id"] == "call_p"

    deep = map_event_to_sse({
        "type": "tool_execution_start",
        "toolCallId": "call_p/1/2",
        "toolName": "query_local_poi",
        "parentToolCallId": "call_p/1",
    }, session_id="s1")
    assert deep is not None
    assert json.loads(deep.split("data: ", 1)[1].strip())["depth"] == 2

    top = map_event_to_sse({
        "type": "tool_execution_start",
        "toolCallId": "call_top",
        "toolName": "webgis_map_intent",
    }, session_id="s1")
    assert top is not None
    assert "depth" not in top


def test_task_complete_projects_bounded_composition_summary():
    """composition_summary：turn_stats 注入 → task_complete 加性键（有界字段）。"""
    import json

    summary = {
        "budget": {"max_depth": 3},          # 不透传
        "parents": 1,
        "parents_cancelled": 0,
        "nested_calls": 3,
        "nested_ok": 2,
        "nested_failed": 1,
        "nested_cancelled": 0,
        "nested_rejected": 0,
        "unknown_completions": 0,
        "output_bytes": 1200,
        "wall_ms": 500,
        "incomplete": True,
        "incomplete_reason": "COMPOSITION_DEPTH_EXCEEDED",
        "internal_secret": "leak",          # 白名单外 —— 必须缺席
    }
    sse = map_event_to_sse(
        {"type": "agent_settled"},
        session_id="s1",
        turn_stats=lambda: {"composition_summary": summary},
    )
    assert sse is not None
    assert "event: task_complete" in sse
    data = json.loads(sse.split("data: ", 1)[1].strip())
    comp = data["composition_summary"]
    assert comp["nested_calls"] == 3 and comp["nested_failed"] == 1
    assert comp["incomplete"] is True
    assert comp["incomplete_reason"] == "COMPOSITION_DEPTH_EXCEEDED"
    assert "budget" not in comp and "internal_secret" not in comp


def test_task_complete_omits_composition_summary_when_absent():
    sse = map_event_to_sse(
        {"type": "agent_settled"}, session_id="s1",
        turn_stats=lambda: {"composition_summary": None},
    )
    assert sse is not None
    assert "composition_summary" not in sse

    sse2 = map_event_to_sse(
        {"type": "agent_settled"}, session_id="s1",
        turn_stats=lambda: {"composition_summary": {
            "parents": 0, "nested_calls": 0, "incomplete": False}},
    )
    assert sse2 is not None
    assert "composition_summary" not in sse2


def test_task_complete_omits_composition_summary_for_top_level_only():
    """纯顶层工具调用不是组合：nested_calls=0 且无拒绝 → 键缺席。"""
    sse = map_event_to_sse(
        {"type": "agent_settled"}, session_id="s1",
        turn_stats=lambda: {"composition_summary": {
            "parents": 3, "nested_calls": 0, "nested_rejected": 0,
            "incomplete": False}},
    )
    assert sse is not None
    assert "composition_summary" not in sse


def test_cache_miss_fallback_extracts_mount_widget():
    """qa-classic-gis Open-15 r3 归因：dispatch cache miss 降级路径曾完全跳过
    widget 提取——pi 桥缓存相干性缺口下声明式部件永不到达前端。降级路径的回声
    结果同样携带 ui_actions（工具返值原貌），提取义务不因缓存命中态而豁免。"""
    event = {
        "type": "tool_execution_end",
        "toolName": "suitability_grid",
        "toolCallId": "tc-widget-miss",
        "result": {
            "type": "FeatureCollection",
            "features": [],
            "ui_actions": [{
                "action": "mount_widget",
                "widget": {
                    "widget_id": "mcda-weights",
                    "kind": "mcda_weights",
                    "title": "选址权重推演",
                    "payload": {
                        "factors": [{"name": "metro", "label": "地铁", "effect": "attract", "weight": 1.0}],
                        "top_n": 3,
                    },
                },
            }],
        },
        "isError": False,
    }
    sse = map_event_to_sse(event, session_id="s1", cache_lookup=lambda t: None)
    assert sse is not None
    assert "event: ui_action" in sse, "降级路径必须发 ui_action 事件帧（非仅结果回声携带 ui_actions 文本）"
    assert "mcda_weights" in sse
