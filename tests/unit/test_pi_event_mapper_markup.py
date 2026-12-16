"""泄漏进文本通道的工具调用标记不进答复（视觉闭环 QA Case 3 r16 T2 / T3）。

缺陷现场：模型把调用语法的收尾标签当文字吐出 —— 流式 token 只有
``"\\n"``、``"</parameter>\\n"``、``"</function>\\n</tool_call_24b82c79>"``，
整段终答没有一句给用户看的话，聊天气泡里是三行标记。
"""
import json

from app.services.chat.pi_event_mapper import (
    _extract_text_from_event,
    is_pure_tool_markup,
    map_event_to_sse,
    strip_tool_call_markup,
)

LEAKED = ["\n", "</parameter>\n", "</function>\n</tool_call_24b82c79>"]


def _text_delta(delta: str, kind: str = "text_delta") -> dict:
    return {
        "type": "message_update",
        "assistantMessageEvent": {"type": kind, "contentIndex": 0, "delta": delta},
    }


def test_pure_markup_deltas_are_not_streamed_as_text():
    for delta in LEAKED[1:]:
        assert is_pure_tool_markup(delta) is True
        assert map_event_to_sse(_text_delta(delta), session_id="s1") is None


def test_normal_text_and_whitespace_are_untouched():
    assert is_pure_tool_markup("\n") is False
    assert is_pure_tool_markup("已完成聚焦：缩放 12.3。") is False
    sse = map_event_to_sse(_text_delta("已完成聚焦：缩放 12.3。"), session_id="s1")
    assert json.loads(sse.split("data: ", 1)[1])["content"] == "已完成聚焦：缩放 12.3。"


def test_reasoning_channel_is_never_filtered():
    # 审计需要看到模型到底写了什么 —— 推理里的标记原样透传。
    assert map_event_to_sse(_text_delta("</parameter>\n", kind="thinking_delta"), session_id="s1") is not None


def test_mixed_delta_keeps_its_words_and_loses_only_the_tags_in_authoritative_text():
    mixed = "已切换底图。</function>"
    # 流式：带文字的增量照发（只按整段过滤，避免逐增量改写造成前后不一致）。
    assert map_event_to_sse(_text_delta(mixed), session_id="s1") is not None
    # 权威文本：剔除标记，文字保留。
    assert strip_tool_call_markup(mixed) == "已切换底图。"
    assert strip_tool_call_markup("") == ""
    assert strip_tool_call_markup("a < b 且 b > c") == "a < b 且 b > c"


def test_authoritative_text_of_a_markup_only_message_is_empty():
    event = {
        "type": "agent_end",
        "messages": [
            {"role": "user", "content": "聚焦放大"},
            {"role": "assistant", "content": [{"type": "text", "text": "".join(LEAKED)}]},
        ],
    }
    assert _extract_text_from_event(event) == ""
    # 有正文的答复只去掉标记：正文原样保留（标记之间的换行留着，不动正文）。
    event["messages"][-1]["content"] = [
        {"type": "text", "text": "已完成。</parameter>\n</function>\n</tool_call_24b82c79>"},
    ]
    assert _extract_text_from_event(event) == "已完成。\n\n"


def test_opening_tag_with_attribute_and_its_scalar_value():
    """r20：调用 list_uploaded_data(limit=1) 之前吐进文本通道的
    ``"<parameter=limit>\\n1"`` —— 整个增量都是调用语法，随后被拼在终答前面。"""
    leaked = "<parameter=limit>\n1"
    assert map_event_to_sse(_text_delta(leaked), session_id="s1") is None
    assert strip_tool_call_markup("\n" + leaked + "\n已完成，地图已显示。") == "\n已完成，地图已显示。"
    # 值紧贴正文（没有空白分隔）也只吃掉标量字面量。
    assert strip_tool_call_markup(leaked + "会话已就绪。") == "会话已就绪。"
    assert strip_tool_call_markup("<parameter=k>5</parameter>") == ""
    # 标签后面是正文而不是字面量：只剔标签，文字保留。
    assert strip_tool_call_markup("<parameter=title>成都市小学分布</parameter>") == "成都市小学分布"
    assert strip_tool_call_markup("<function=max>3 个区</function>") == "个区"
