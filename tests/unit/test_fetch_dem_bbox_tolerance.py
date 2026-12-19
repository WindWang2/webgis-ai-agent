"""fetch_dem bbox 形态容忍回归（Open-6 r2 观察项）。

r2 实证：模型把 bbox 传成 JSON 数组（`[138.6,35.2,138.9,35.5]`）而非
逗号文本——数组是 JSON 工具调用的自然产物形态。工具面应两种形态
都接受（与 cartography 族 OptNumListArg 同纪律），非法输入仍诚实报错。
"""
from __future__ import annotations

import asyncio

import pytest

import app.tools.remote_sensing as rs


def _make_tool():
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    rs.register_rs_tools(reg)
    return reg.get("fetch_dem")


def test_bbox_array_form_accepted(monkeypatch):
    captured = {}

    async def fake_fetch_dem(parts):
        captured["parts"] = parts
        return {"status": "ok", "bbox": parts}

    monkeypatch.setattr(rs.spectral_engine, "fetch_dem", fake_fetch_dem)
    tool = _make_tool()
    out = asyncio.run(tool(bbox=[138.6, 35.2, 138.9, 35.5]))
    assert "error" not in out, out
    assert captured.get("parts") == [138.6, 35.2, 138.9, 35.5]


def test_bbox_json_string_array_accepted(monkeypatch):
    async def fake_fetch_dem(parts):
        return {"status": "ok", "bbox": parts}

    monkeypatch.setattr(rs.spectral_engine, "fetch_dem", fake_fetch_dem)
    tool = _make_tool()
    out = asyncio.run(tool(bbox="[138.6, 35.2, 138.9, 35.5]"))
    assert "error" not in out, out


def test_bbox_comma_string_still_works(monkeypatch):
    async def fake_fetch_dem(parts):
        return {"status": "ok", "bbox": parts}

    monkeypatch.setattr(rs.spectral_engine, "fetch_dem", fake_fetch_dem)
    tool = _make_tool()
    out = asyncio.run(tool(bbox="138.6,35.2,138.9,35.5"))
    assert "error" not in out, out


def test_bbox_garbage_still_honest_error(monkeypatch):
    async def fake_fetch_dem(parts):
        return {"status": "ok"}

    monkeypatch.setattr(rs.spectral_engine, "fetch_dem", fake_fetch_dem)
    tool = _make_tool()
    out = asyncio.run(tool(bbox="not a bbox"))
    assert "error" in out
    out2 = asyncio.run(tool(bbox=[1.0, 2.0]))
    assert "error" in out2
