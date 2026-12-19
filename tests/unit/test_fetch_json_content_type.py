"""fetch_external_json 对误标 mimetype 的公开端点的容忍性回归（Open-8 前置）。

实证：NASA EONET v3 上游真实行为——JSON 正文配 ``Content-Type:
application/rss+xml``（Apache 配置怪癖）。通用取数缝按「JSON 解析成败」
而非「声明的 mimetype」判合法性：解析失败仍 typed error，误标不误杀。
"""
from __future__ import annotations

import asyncio

import pytest

import app.tools.public_fetch_tools as pft
from app.tools.registry import ToolRegistry


def _make_tool():
    reg = ToolRegistry()
    pft.register_public_fetch_tools(reg)
    return reg.get("fetch_external_json")


def test_fetch_passes_lenient_content_type_to_cache(monkeypatch, tmp_path):
    """通用缝必须 json_content_type=None 调用 cached_get_json（容忍误标端点）。"""
    captured = {}

    async def fake_cached_get_json(provider, url, params=None, **kwargs):
        captured.update(kwargs)
        return {"events": [{"id": "EONET_1"}]}

    monkeypatch.setattr(pft, "cached_get_json", fake_cached_get_json)
    # 隔离工作区根（避免污染真实会话目录）
    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)

    tool = _make_tool()
    out = asyncio.run(tool(
        url="https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=60",
        session_id="sess-test",
    ))
    assert out.get("success") is True, out
    assert "json_content_type" in captured, (
        f"cached_get_json 未收到 json_content_type kwarg，实际 kwargs={sorted(captured)}"
    )
    assert captured["json_content_type"] is None
    # 载荷落盘
    import json as _json
    from pathlib import Path
    written = Path(tmp_path / "fetched").glob("*.json")
    assert any(True for _ in written), "payload 未写入工作区"


def test_unparseable_body_still_typed_error(monkeypatch, tmp_path):
    """正文非 JSON（HTML 错误页等）时上游层已产 error doc——工具面 typed 披露不吞。"""
    async def fake_cached_get_json(provider, url, params=None, **kwargs):
        return {"error": "JSON decode error: unexpected mimetype"}

    monkeypatch.setattr(pft, "cached_get_json", fake_cached_get_json)
    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)

    tool = _make_tool()
    out = asyncio.run(tool(
        url="https://eonet.gsfc.nasa.gov/api/v3/events",
        session_id="sess-test",
    ))
    assert out.get("success") is False
    assert out.get("code") == "upstream_error"
