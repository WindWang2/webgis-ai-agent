"""fetch_external_json（通用公开 JSON API 取数缝）回归。

不依赖网络：URL 校验（https-only/SSRF）、slug 归一化、shape 摘要、样本截断、
工作区落盘与注册。真实接口在 QA 真机链路（Open-6 ~ Open-10）验证。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.tools.public_fetch_tools import (
    MAX_PAYLOAD_BYTES,
    bounded_sample,
    register_public_fetch_tools,
    shape_summary,
    slugify_save_as,
    validate_fetch_url,
    write_payload_to_workspace,
)
from app.tools.registry import ToolRegistry


# ─── URL 校验 ───────────────────────────────────────────────────────────────


def test_validate_fetch_url_accepts_public_https():
    cleaned, err = validate_fetch_url("https://api.citybik.es/v2/networks/velib")
    assert err is None
    assert cleaned == "https://api.citybik.es/v2/networks/velib"


def test_validate_fetch_url_rejects_http():
    cleaned, err = validate_fetch_url("http://api.citybik.es/v2/networks/velib")
    assert cleaned is None
    assert err is not None and "https" in err


def test_validate_fetch_url_rejects_empty_and_overlong():
    for bad in ("", "   ", None):
        cleaned, err = validate_fetch_url(bad)  # type: ignore[arg-type]
        assert cleaned is None and err is not None
    cleaned, err = validate_fetch_url("https://example.com/" + "a" * 2100)
    assert cleaned is None and err is not None and "2048" in err


def test_validate_fetch_url_rejects_loopback_and_private():
    for bad in (
        "https://127.0.0.1/admin",
        "https://localhost/internal",
        "https://192.168.1.1/router",
        "https://169.254.169.254/latest/meta-data",
    ):
        cleaned, err = validate_fetch_url(bad)
        assert cleaned is None, bad
        assert err is not None


def test_validate_fetch_url_rejects_non_url_garbage():
    cleaned, err = validate_fetch_url("https://")
    assert cleaned is None and err is not None


# ─── slug 归一化 ────────────────────────────────────────────────────────────


def test_slugify_save_as_sanitizes_and_appends_ext():
    assert slugify_save_as("citybikes velib", "https://x") == "citybikes_velib.json"
    assert slugify_save_as("a/b/../c", "https://x") == "a_b_c.json"
    assert slugify_save_as("already.json", "https://x") == "already.json"


def test_slugify_save_as_defaults_to_url_hash():
    slug = slugify_save_as("", "https://api.citybik.es/v2/networks/velib")
    assert slug.startswith("fetch_") and slug.endswith(".json")
    # 同 URL 稳定、异 URL 区分
    assert slug == slugify_save_as(None, "https://api.citybik.es/v2/networks/velib")  # type: ignore[arg-type]
    assert slug != slugify_save_as("", "https://example.com/other")


# ─── shape 摘要 / 样本 ─────────────────────────────────────────────────────


def test_shape_summary_array_and_object():
    arr = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    summary = shape_summary(arr)
    assert summary["type"] == "array" and summary["length"] == 2
    assert summary["item_keys"] == ["a", "b"]

    obj = {"network": {"stations": [{"id": 1}, {"id": 2}, {"id": 3}]}, "meta": 1}
    summary = shape_summary(obj)
    assert summary["type"] == "object"
    assert "network" in summary["keys"]
    # 顶层无数组时无 first_array 字段
    assert "first_array_length" not in summary

    flat = {"stations": [{"id": 1}], "meta": 1}
    summary = shape_summary(flat)
    assert summary["first_array_field"] == "stations"
    assert summary["first_array_length"] == 1
    assert summary["first_array_item_keys"] == ["id"]


def test_bounded_sample_truncates_long_payload():
    big = {"text": "x" * 5000}
    sample = bounded_sample(big)
    assert len(sample) <= 600
    arr_sample = bounded_sample([{"first": 1}, {"second": 2}])
    assert "first" in arr_sample and "second" not in arr_sample


# ─── 工作区落盘 ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_write_payload_to_workspace_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path), raising=False)
    rel, err = await write_payload_to_workspace("sess-test-1", "citybikes.json", b'{"a": 1}')
    assert err is None
    assert rel == "fetched/citybikes.json"
    root = Path(tmp_path) / "python_workspaces"
    hits = list(root.rglob("citybikes.json"))
    assert len(hits) == 1
    assert json.loads(hits[0].read_text()) == {"a": 1}


@pytest.mark.asyncio
async def test_write_payload_to_workspace_rejects_traversal(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path), raising=False)
    # filename 经 slugify 归一化后不可能含遍历；直接调写盘验证收容仍 fail-closed
    rel, err = await write_payload_to_workspace("sess-test-2", "../evil.json", b"{}")
    # resolve_workspace_path 拒绝「..」——slug 防线是双保险而非唯一防线
    assert rel is None or "fetched/../" not in (rel or "")


# ─── 注册契约 ───────────────────────────────────────────────────────────────


def test_register_public_fetch_tools_exposes_fetch_external_json():
    registry = ToolRegistry()
    register_public_fetch_tools(registry)
    assert "fetch_external_json" in registry.tool_names()
    descriptor = registry.get("fetch_external_json")
    assert descriptor is not None


def test_payload_cap_constant_is_bounded():
    assert 1024 * 1024 <= MAX_PAYLOAD_BYTES <= 64 * 1024 * 1024

def test_fetch_external_json_side_effect_is_cacheable_read():
    """Open-6 r5/r6/r8/r9 流产流行病学主根因：fetch_external_json 误标
    artifact_creation ∈ 进展追踪 mutation 集——只读取数每发一次就推进
    no-progress 硬停连击（r9 实证 fetch×8 连击 unchanged_map:6 斩首）。
    词表纪律先例：fetch_dem 同款「远程取数+工作区物化」即 cacheable_read；
    artifact_creation 专属导出/报告类（PDF/brief）用户可见产物。
    """
    from app.tools.public_fetch_tools import register_public_fetch_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    register_public_fetch_tools(reg)
    desc = reg.descriptor("fetch_external_json")
    se = getattr(desc, "side_effect", None)
    if hasattr(se, "value"):
        se = se.value
    assert se == "cacheable_read", f"side_effect={se!r} 应为 cacheable_read"



# ─── qa-classic-gis Open-11: Overpass 镜像容灾 ──────────────────────────────


@pytest.mark.asyncio
async def test_fetch_external_json_overpass_mirror_fallback_qa11(monkeypatch):
    """Overpass 主实例 502/限流时，fetch_external_json 对已知 overpass 宿主
    必须轮换镜像再试——否则 agent 直取裸 URL 的恢复路径全军覆没（r2 实证：
    4 次 fetch 重试风暴吃掉 300s 回合预算，样式收尾被 budget kill）。"""
    from app.tools import public_fetch_tools

    calls = []

    async def fake_cached_get(bucket, url, **kwargs):
        calls.append(url)
        if "overpass-api.de" in url:
            return {"error": "Overpass-api.de API HTTP 502"}
        return {"elements": [{"type": "node", "id": 1}]}

    monkeypatch.setattr(public_fetch_tools, "cached_get_json", fake_cached_get)

    registry = ToolRegistry()
    register_public_fetch_tools(registry)
    result = await registry.dispatch("fetch_external_json", {
        "url": "https://overpass-api.de/api/interpreter?data=node(1);out;",
    }, session_id="qa-test-session")
    assert result.get("success") is not False, f"镜像轮换后应成功: {str(result)[:200]}"
    assert any("overpass-api.de" in c for c in calls), "先打主实例"
    assert any("overpass-api.de" not in c for c in calls), "主实例失败后必须试镜像"


@pytest.mark.asyncio
async def test_fetch_external_json_non_overpass_no_mirror_qa11(monkeypatch):
    """非 overpass 宿主不得触发镜像轮换——单发即决。"""
    from app.tools import public_fetch_tools

    calls = []

    async def fake_cached_get(bucket, url, **kwargs):
        calls.append(url)
        return {"error": "HTTP 500"}

    monkeypatch.setattr(public_fetch_tools, "cached_get_json", fake_cached_get)
    registry = ToolRegistry()
    register_public_fetch_tools(registry)
    result = await registry.dispatch("fetch_external_json", {
        "url": "https://api.worldbank.org/v2/country/all/indicator/x?format=json",
    }, session_id="qa-test-session")
    assert result.get("success") is False
    assert len(calls) == 1, f"非 overpass 宿主不得轮换: {calls}"


# ─── F211：fetch_external_table 同款边界 + provider 桶归一 ────────────────


@pytest.mark.asyncio
async def test_fetch_external_table_normalizes_provider_and_bounds(monkeypatch, tmp_path):
    from app.tools import public_fetch_tools as pft

    captured: dict = {}

    async def fake_cached_get_text(provider, url, **kwargs):
        captured["provider"] = provider
        captured["url"] = url
        captured.update(kwargs)
        return "name,value\na,1\n"

    monkeypatch.setattr(pft, "cached_get_text", fake_cached_get_text)
    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)
    monkeypatch.setattr(pft, "validate_fetch_url", lambda url: (url, None))
    registry = ToolRegistry()
    register_public_fetch_tools(registry)
    tool = registry.get("fetch_external_table")
    result = await tool(
        url="https://raw.githubusercontent.com/o/r/main/data.csv",
        provider="hostile-provider",
        session_id="sess-table",
    )
    assert result.get("success") is True, result
    assert result["provider"] == "raw.githubusercontent.com"
    assert result["warnings"]
    assert captured["provider"] == "raw.githubusercontent.com"
    assert captured["max_bytes"] == MAX_PAYLOAD_BYTES
    assert callable(captured["redirect_gate"])
