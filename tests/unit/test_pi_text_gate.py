"""模型文本通道的放行闸（视觉闭环 QA r22 Case 2 / Case 6）。

聊天气泡是整轮文本流的原样拼接，两类结构性泄漏会直达用户：
- Case 2：终答所在的文本块以调用头开头，拖着一段自言自语，到 ``</think_<id>``
  之后才是正文；
- Case 6：一次工具调用之前吐了 45,400 字符的自言自语，之后才是干净的终答。
"""
import json

import pytest

from app.services.chat.pi_event_mapper import (
    _extract_text_from_event,
    map_event_to_sse,
    strip_tool_call_markup,
)
from app.services.chat.pi_text_gate import (
    NARRATION_CAP,
    TurnTextGate,
    split_after_think,
    starts_with_call_header,
    user_facing_text,
)

ANSWER = "已完成成都市小学空间分布图：\n\n- **全市视角**：自动点聚合。\n- **街道视角**：分级圆。"


def _msg(kind, **fields):
    return {"type": "message_update",
            "assistantMessageEvent": {"type": kind, "contentIndex": 0, **fields}}


def _text(sse_list, session_id="s1"):
    out = []
    for sse in filter(None, sse_list):
        for frame in sse.split("\n\n"):
            if frame.startswith("event: token"):
                out.append(json.loads(frame.split("data: ", 1)[1])["content"])
    return "".join(out)


def _stream(gate, deltas, *, session_id="s1", kinds=None):
    """按厂商顺序喂文本块：text_start → deltas → text_end；返回放行的文本。"""
    out = [map_event_to_sse(_msg("text_start"), session_id, text_gate=gate)]
    for i, delta in enumerate(deltas):
        event = _msg(kinds[i] if kinds else "text_delta", delta=delta)
        out.append(map_event_to_sse(event, session_id, text_gate=gate))
    out.append(map_event_to_sse(_msg("text_end", content=""), session_id, text_gate=gate))
    return _text(out)


# ── 普通文本：照常流式 ────────────────────────────────────────────────────

def test_prose_streams_as_before_and_a_long_final_answer_is_flushed_in_full():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    long_answer = "".join(f"第{i}句。" for i in range(300))       # 1500 字符
    deltas = [long_answer[i:i + 7] for i in range(0, len(long_answer), 7)]
    streamed = _stream(gate, deltas)
    assert streamed == long_answer[:NARRATION_CAP]
    # 段的去向是「回合末尾」：溢出补发，一个字不丢
    tail = _text([map_event_to_sse({"type": "message_end"}, "s1", text_gate=gate)])
    assert streamed + tail == long_answer
    assert gate.released == len(long_answer) - NARRATION_CAP
    assert gate.dropped_narration == 0


def test_short_answer_streams_token_by_token():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    deltas = ["已完成", "聚焦", "：缩放 12.3。"]
    assert _stream(gate, deltas) == "".join(deltas)


def test_leading_whitespace_is_held_only_until_the_first_visible_character():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    assert gate.on_text_delta("\n\n") == ""
    assert gate.on_text_delta("已") == "\n\n已"
    assert gate.on_text_delta("完成。") == "完成。"


@pytest.mark.parametrize("head", [" to=functions.webgis_cartography_status",
                                  "\nassistant to=functions.query_local_poi"])
def test_only_a_block_that_opens_with_a_call_header_is_held(head):
    assert starts_with_call_header(head) is True
    assert starts_with_call_header("完成。") is False
    # 调用头的前缀 / 纯空白：还没法判定
    assert starts_with_call_header("  ") is None
    assert starts_with_call_header(" to=fun") is None
    assert starts_with_call_header("assistant") is None
    # 正文里提到调用头不算（只看开头）
    assert starts_with_call_header("我调用了 to=functions.x 取数。") is False


# ── Case 6：调用前叙述的溢出 ──────────────────────────────────────────────

def test_narration_flood_before_a_tool_call_is_capped_and_its_overflow_dropped():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    flood = ("comment? Wait output? It seems tool call rendered odd due no closing? " * 700)[:45_400]
    deltas = [flood[i:i + 9] for i in range(0, len(flood), 9)]
    shown = _stream(gate, deltas)
    assert shown == flood[:NARRATION_CAP]
    # 随后是工具调用：没放行的全部丢弃，段重新计数
    for kind in ("toolcall_start", "toolcall_delta", "toolcall_end"):
        map_event_to_sse(_msg(kind, toolCall={"name": "x", "arguments": "{}"}), "s1", text_gate=gate)
    assert gate.dropped_narration == len(flood) - NARRATION_CAP
    # 之后的终答照常完整流式
    assert _stream(gate, [ANSWER]) == ANSWER


def test_overflow_of_a_narration_run_is_dropped_even_across_text_blocks():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    first = "甲" * 500
    second = "乙" * 400
    assert _stream(gate, [first]) == first
    assert _stream(gate, [second]) == "乙" * (NARRATION_CAP - 500)
    map_event_to_sse({"type": "tool_execution_start", "toolCallId": "c1"}, "s1", text_gate=gate)
    assert gate.dropped_narration == 900 - NARRATION_CAP


# ── Case 2：调用头开头的终答块 ────────────────────────────────────────────

def test_header_led_final_block_releases_only_what_follows_the_think_close():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    deltas = [
        " to=functions.webgis_cartography_status", "  (commentary)  ...",
        " total输出不全，因为截断? truncated? It gives weird.",
        "</think_24b82c79>",            # 整段都是标记的增量：不进气泡
        "已完成成都市各区县小学数量分层设色专题图：", "\n- 分级：5 级分位数分类",
    ]
    assert _stream(gate, deltas) == ""
    released = _text([map_event_to_sse({"type": "agent_end", "messages": []}, "s1", text_gate=gate)])
    assert released == "已完成成都市各区县小学数量分层设色专题图：\n- 分级：5 级分位数分类"
    assert gate.dropped_header == 0


def test_header_led_narration_before_a_tool_call_is_dropped_entirely():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    assert _stream(gate, [" to=functions.query_local_poi", '{"district":"成都市"}']) == ""
    map_event_to_sse(
        _msg("toolcall_start", toolCall={"name": "query_local_poi", "arguments": "{}"}),
        "s1", text_gate=gate)
    assert gate.dropped_narration > 0 and gate.released == 0
    assert _stream(gate, [ANSWER]) == ANSWER


def test_header_led_block_without_an_answer_yields_nothing():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    _stream(gate, [" to=functions.a", " waiting for result"])
    assert _text([map_event_to_sse({"type": "message_end"}, "s1", text_gate=gate)]) == ""
    assert gate.dropped_header > 0


def test_header_block_then_a_prose_block_in_the_same_run_keep_their_order():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    assert _stream(gate, [" to=functions.a", " ...", "</think_1>"]) == ""
    # 调用头块还没结算：其后的块不能越过它先放行
    assert _stream(gate, ["正文。"]) == ""
    assert _text([map_event_to_sse({"type": "message_end"}, "s1", text_gate=gate)]) == "正文。"


def test_think_close_without_a_header_also_starts_the_user_facing_text():
    assert split_after_think("自言自语</think_24b82c79>正文。") == "正文。"
    assert split_after_think("没有闭合标签") == "没有闭合标签"
    assert user_facing_text("a</think>正文<tool_call_1>", clean=strip_tool_call_markup) == "正文"


# ── 其余通道不受影响 ─────────────────────────────────────────────────────

def test_reasoning_channel_is_untouched_and_tool_events_still_map():
    gate = TurnTextGate(clean=strip_tool_call_markup)
    sse = map_event_to_sse(_msg("thinking_delta", delta="</parameter>\n"), "s1", text_gate=gate)
    assert json.loads(sse.split("data: ", 1)[1])["is_reasoning"] is True
    call = _msg("toolcall_end", toolCall={"name": "zoom_to_layer", "arguments": {"a": 1}})
    assert map_event_to_sse(call, "s1", text_gate=gate).startswith("event: tool_call")


def test_without_a_gate_the_mapper_behaves_as_before():
    leaked = [" to=functions.x", " ...", "</think_24b82c79>", "正文。"]
    out = [map_event_to_sse(_msg("text_delta", delta=d), "s1") for d in leaked]
    assert _text(out) == " to=functions.x ...正文。"          # 只有标记增量被丢弃


def test_authoritative_text_keeps_only_the_user_facing_part():
    content = [{"type": "text", "text":
                " to=functions.webgis_cartography_status  (commentary) …自言自语…"
                "</think_24b82c79>" + ANSWER}]
    assert _extract_text_from_event({"type": "agent_end", "messages": [
        {"role": "assistant", "content": content}]}) == ANSWER
    # 以调用头开头而没有正文的整段：不算答复
    assert _extract_text_from_event({"type": "agent_end", "messages": [
        {"role": "assistant", "content": [{"type": "text", "text": " to=functions.x 等结果…"}]}]}) == ""
    # 正文里夹着标记：只剔标记
    assert _extract_text_from_event({"type": "agent_end", "messages": [
        {"role": "assistant", "content": [{"type": "text", "text": "已完成。</tool_call_1>"}]}]}) == "已完成。"

