"""storymap_author 工具面接线回归（Open-10 前置）。

薄工具层：JSON 字符串 stations 容忍、非法输入诚实错误、保存走
save_story_spec 同一缝（revision 回传）。
"""
from __future__ import annotations

import asyncio
import json

import pytest


def _registry():
    from app.tools.registry import ToolRegistry
    from app.tools.storymap_tools import register_storymap_tools

    reg = ToolRegistry()
    register_storymap_tools(reg)
    return reg


def _stations_json(n=2):
    return json.dumps([
        {
            "title": f"站{i+1}",
            "narrative": f"简介{i+1}",
            "image_url": f"https://upload.wikimedia.org/x{i}.jpg",
            "center": [12.49 + i * 0.01, 41.89],
        }
        for i in range(n)
    ], ensure_ascii=False)


def test_json_string_stations_accepted():
    """模型常把数组序列化成 JSON 文本 —— 工具面容忍并解析。"""
    reg = _registry()
    tool = reg.get("storymap_author")
    assert tool is not None
    # 无 db 环境下会话不存在 → 诚实错误而非崩溃；但 spec 构造必须已成功
    out = asyncio.run(tool(stations=_stations_json(), session_id="nonexistent-sess"))
    # 会话不存在 / db 不可用都在构造之后 —— 证明 JSON 解析+spec 构造成功
    assert "导览参数非法" not in str(out.get("error", ""))
    assert "stations 不是合法 JSON" not in str(out.get("error", ""))


def test_invalid_stations_produce_honest_error():
    reg = _registry()
    tool = reg.get("storymap_author")
    out = asyncio.run(tool(
        stations=[{"title": "只有标题"}], session_id="s",
    ))
    assert "error" in out
    assert "导览参数非法" in out["error"]


def test_non_json_string_rejected_with_parse_error():
    reg = _registry()
    tool = reg.get("storymap_author")
    out = asyncio.run(tool(stations="{not json", session_id="s"))
    assert "stations 不是合法 JSON" in str(out.get("error", ""))


def test_javascript_image_url_rejected():
    reg = _registry()
    tool = reg.get("storymap_author")
    out = asyncio.run(tool(
        stations=[{
            "title": "x", "narrative": "y", "center": [12.4, 41.9],
            "image_url": "javascript:alert(1)",
        }],
        session_id="s",
    ))
    assert "image_url" in str(out.get("error", ""))
