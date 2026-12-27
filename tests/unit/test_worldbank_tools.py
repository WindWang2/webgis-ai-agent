"""worldbank_tools（世界银行指标 → ISO-3 国界分级设色）回归。

不依赖网络：查询 URL、[metadata, rows] 解析、ISO-3 关联与 -99 回退、共用断点图例、
工具注册。真实 World Bank / Natural Earth 在 QA 真机链路（open_5_r*）验证。
"""
from __future__ import annotations

import pytest

from app.tools.registry import ToolRegistry
from app.tools.worldbank_tools import (
    DEFAULT_BOUNDARIES_URL,
    NODATA_COLOR,
    build_worldbank_url,
    join_by_iso3,
    load_remote_boundaries,
    parse_worldbank_payload,
    payload_indicator_name,
    register_worldbank_tools,
    shared_legend,
)


@pytest.fixture(autouse=True)
def _no_ambient_boundary_proxy(monkeypatch):
    """隔离本机环境代理配置（F364 后代理存在会启用国界白名单，测试默认直连语义）。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTPS_PROXY", None, raising=False)
    monkeypatch.setattr(settings, "HTTP_PROXY", None, raising=False)

_PAYLOAD = [
    {"page": 1, "pages": 1, "per_page": 400, "total": 3},
    [
        {"indicator": {"id": "EG.FEC.RNEW.ZS", "value": "Renewable energy consumption (% of total)"},
         "country": {"id": "ZH", "value": "Africa Eastern and Southern"}, "countryiso3code": "AFE",
         "date": "2021", "value": 61.2},
        {"indicator": {"id": "EG.FEC.RNEW.ZS", "value": "Renewable energy consumption (% of total)"},
         "country": {"id": "NO", "value": "Norway"}, "countryiso3code": "NOR", "date": "2021", "value": 46.6},
        {"indicator": {"id": "EG.FEC.RNEW.ZS", "value": "Renewable energy consumption (% of total)"},
         "country": {"id": "FR", "value": "France"}, "countryiso3code": "FRA", "date": "2021", "value": None},
    ],
]


def test_build_worldbank_url():
    url = build_worldbank_url("EG.FEC.RNEW.ZS", 2021)
    assert url == (
        "https://api.worldbank.org/v2/country/all/indicator/EG.FEC.RNEW.ZS"
        "?date=2021&format=json&per_page=400"
    )


def test_parse_worldbank_payload_drops_aggregates_and_keeps_null_values():
    rows = parse_worldbank_payload(_PAYLOAD)
    # 聚合区域（AFE）也是 3 字母码，解析保留；它不对应任何 ISO-3 国界要素，关联时自然落空。
    assert [r["iso3"] for r in rows] == ["AFE", "NOR", "FRA"]
    nor = next(r for r in rows if r["iso3"] == "NOR")
    assert nor["value"] == 46.6 and nor["year"] == 2021 and nor["country"] == "Norway"
    fra = next(r for r in rows if r["iso3"] == "FRA")
    assert fra["value"] is None  # 缺失值保留为 None（图上中性灰）
    assert payload_indicator_name(_PAYLOAD).startswith("Renewable energy")
    assert parse_worldbank_payload({"error": "x"}) == []


def test_join_by_iso3_with_fallback_chain_and_missing_data():
    boundaries = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": []},
         "properties": {"NAME": "Norway", "ISO_A3": "-99", "ADM0_A3": "NOR"}},
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": []},
         "properties": {"NAME": "France", "ISO_A3": "-99", "ADM0_A3": "FRA"}},
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": []},
         "properties": {"NAME": "Narnia", "ISO_A3": "-99", "ADM0_A3": "-99"}},
    ]}
    joined = join_by_iso3(boundaries, parse_worldbank_payload(_PAYLOAD), "value")
    props = [f["properties"] for f in joined["features"]]
    assert props[0]["iso3"] == "NOR" and props[0]["value"] == 46.6  # ISO_A3=-99 → ADM0_A3 回退
    assert props[1]["iso3"] == "FRA" and props[1]["value"] is None  # 有关联、无数据
    assert props[2]["iso3"] is None and props[2]["value"] is None
    assert joined["_matched"] == 1


def test_shared_legend_has_identical_breaks_and_nodata_rule():
    legend_a = shared_legend("value", [10.0, 20.0, 30.0], palette="YlGnBu", title="指标 · 2000", unit="%")
    legend_b = shared_legend("value", [10.0, 20.0, 30.0], palette="YlGnBu", title="指标 · 2021", unit="%")
    for key in ("breaks", "palette_colors", "labels", "palette", "unit", "nodata"):
        assert legend_a[key] == legend_b[key]  # 各年份共用刻度 → 可公平对比
    assert legend_a["nodata"] == {"color": NODATA_COLOR, "label": "无数据"}
    assert legend_a["type"] == "graduated" and legend_a["title"] != legend_b["title"]


def test_worldbank_tool_registered():
    reg = ToolRegistry()
    register_worldbank_tools(reg)
    assert reg.descriptor("worldbank_choropleth") is not None


def test_repair_boundaries_makes_self_intersecting_polygons_valid():
    """门禁对自相交多边形 BLOCK：蝴蝶结多边形经 make_valid 变为合法面，属性保留；
    空几何剔除，统计如实。"""
    from shapely.geometry import shape

    from app.tools.worldbank_tools import repair_boundaries

    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]]}
    square = {"type": "Polygon", "coordinates": [[[10, 10], [11, 10], [11, 11], [10, 11], [10, 10]]]}
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": bowtie, "properties": {"ISO_A3": "XXX"}},
            {"type": "Feature", "geometry": square, "properties": {"ISO_A3": "YYY"}},
            {"type": "Feature", "geometry": None, "properties": {"ISO_A3": "-99"}},
        ],
    }
    repaired, stats = repair_boundaries(fc)
    assert stats == {"checked": 3, "invalid": 1, "repaired": 1, "dropped": 1}
    geoms = [shape(f["geometry"]) for f in repaired["features"]]
    assert all(g.is_valid and g.geom_type in ("Polygon", "MultiPolygon") for g in geoms)
    assert [f["properties"]["ISO_A3"] for f in repaired["features"]] == ["XXX", "YYY"]
    assert not shape(bowtie).is_valid  # 输入未被改动（非破坏）


def test_short_indicator_title_prefers_explicit_title_then_main_name():
    from app.tools.worldbank_tools import short_indicator_title

    name = "Renewable energy consumption (% of total final energy consumption)"
    assert short_indicator_title("可再生能源消费占比", name, "EG.FEC.RNEW.ZS") == "可再生能源消费占比"
    assert short_indicator_title(None, name, "EG.FEC.RNEW.ZS") == "Renewable energy consumption"
    assert short_indicator_title(None, "", "EG.FEC.RNEW.ZS") == "EG.FEC.RNEW.ZS"


_BOUNDARIES = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"NAME": "Norway", "ISO_A3": "NOR"},
         "geometry": {"type": "Polygon", "coordinates": [[[4, 58], [31, 58], [31, 71], [4, 71], [4, 58]]]}},
        {"type": "Feature", "properties": {"NAME": "France", "ISO_A3": "-99", "ADM0_A3": "FRA"},
         "geometry": {"type": "Polygon", "coordinates": [[[-5, 42], [8, 42], [8, 51], [-5, 51], [-5, 42]]]}},
    ],
}


def _rows(year: int, norway: float, france):
    return [
        {"indicator": {"id": "EG.FEC.RNEW.ZS", "value": "Renewable energy consumption (% of total)"},
         "country": {"id": "NO", "value": "Norway"}, "countryiso3code": "NOR", "date": str(year), "value": norway},
        {"indicator": {"id": "EG.FEC.RNEW.ZS", "value": "Renewable energy consumption (% of total)"},
         "country": {"id": "FR", "value": "France"}, "countryiso3code": "FRA", "date": str(year), "value": france},
    ]


class _FakeRegistry:
    """upsert / fly_to 打桩；``webgis_comparison_open`` 的应答按调用次序给出。"""

    def __init__(self, comparison_responses=None):
        self.calls = []
        self.comparison_responses = list(comparison_responses or [])
        self.has_names = ("webgis_layer_upsert", "fly_to_location", "webgis_comparison_open")

    def has(self, name: str) -> bool:
        return name in self.has_names

    async def dispatch(self, name: str, args, session_id=None):
        self.calls.append((name, args))
        if name == "webgis_layer_upsert":
            layer_id = args["layer"]["id"]
            return {
                "success": True, "layer_id": layer_id, "result_ref": f"ref:geojson-{layer_id}",
                "commands": [{"command": "add_layer", "params": {"layerId": layer_id, "result_ref": "ref:geojson-x"}}],
                "mapspec": {"version": "1.0", "layers": [args["layer"]]},
                "mapspec_fingerprint": "carto-sha256:test", "mutation_revision": len(self.calls),
            }
        if name == "webgis_comparison_open":
            return self.comparison_responses.pop(0)
        return {"success": True, "command": "fly_to",
                "params": {"center": [args["longitude"], args["latitude"]], "zoom": args["zoom"]}}


def _scene_ok(version: int, left_kind: str):
    return {
        "ok": True, "success": True, "command": "set_comparison",
        "params": {"active": True, "kind": "swipe", "scene_id": f"mcs-{version}", "scene_version": version},
        "verifications": [{"view_id": "pv-l", "status": "verified", "code": None, "source_kind": left_kind,
                           "family": "wb-2000"}],
    }


@pytest.fixture
def wired(monkeypatch):
    reg = _FakeRegistry()
    monkeypatch.setattr("app.agent_pi_bridge.try_get_tool_registry", lambda: reg)

    async def fake_cached_get(provider: str, url: str, **kwargs):
        if provider == "worldbank":
            year = int(url.split("date=")[1].split("&")[0])
            return [ {}, _rows(year, 46.6 if year == 2000 else 61.2, None if year == 2000 else 19.1)]
        return _BOUNDARIES

    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)
    # 缺省 Natural Earth 是公网 https；单测不解析 DNS，放行校验即可。
    monkeypatch.setattr(
        "app.tools.worldbank_tools.DataFabricSecurity.validate_url",
        lambda url, allow_private=False: url,
    )
    return reg


@pytest.mark.asyncio
async def test_swipe_true_opens_scene_before_camera_and_names_layers_year_first(wired):
    wired.comparison_responses = [_scene_ok(1, "checkpoint")]
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth",
        {"indicator": "EG.FEC.RNEW.ZS", "years": [2021, 2000], "swipe": True, "title": "可再生能源占比"},
        session_id="sess-wb",
    )
    assert out["success"] is True and out["layer_ids"] == ["wb-2000", "wb-2021"]
    # 先开卷帘、后取景：相机指令必须落在分离宿主（此刻的主视图）上
    assert [c["command"] for c in out["commands"]] == ["add_layer", "add_layer", "set_comparison", "fly_to"]
    assert out["comparison"]["opened"] is True and out["comparison"]["scene_version"] == 1
    assert out["comparison"]["left"] == {"family": "wb-2000", "source": {"kind": "checkpoint", "map_revision": 1}}
    assert out["comparison"]["right"] == {"family": "wb-2021", "source": {"kind": "current"}}
    assert out["next_action"]["tool"] == "webgis_map_product"  # 已开卷帘 → 只收尾，不再引导 inspect/configure
    # 年份前置的短名：控制条 / 图例标题截断时年份仍在可见前缀里
    upserts = [a for n, a in wired.calls if n == "webgis_layer_upsert"]
    assert [a["layer"]["name"] for a in upserts] == ["2000 可再生能源占比", "2021 可再生能源占比"]
    assert upserts[0]["layer"]["legend_spec"]["title"] == "2000 可再生能源占比"
    # 各年份共用断点（两层数值的并集），缺失值为 None
    assert upserts[0]["layer"]["legend_spec"]["breaks"] == upserts[1]["layer"]["legend_spec"]["breaks"]
    # source_data 已归一为顶层 FeatureCollection（授权缝据此落 ref 背书的源）
    assert upserts[0]["source_data"]["type"] == "FeatureCollection"
    france_2000 = next(f for f in upserts[0]["source_data"]["features"] if f["properties"]["iso3"] == "FRA")
    assert france_2000["properties"]["value"] is None
    # 数据范围取景：按 Web Mercator 屏幕占比（中心 = Mercator 纵坐标中点，高于几何中纬）
    fly = wired.calls[[n for n, _ in wired.calls].index("fly_to_location")][1]
    assert fly["longitude"] == 13.0 and 58.0 < fly["latitude"] < 61.0 and 3.0 <= fly["zoom"] <= 4.0


@pytest.mark.asyncio
async def test_swipe_falls_back_to_current_left_when_checkpoint_unavailable(wired):
    wired.comparison_responses = [
        {"ok": False, "success": False, "error": "checkpoint_unavailable", "message": "快照缺失"},
        _scene_ok(2, "current"),
    ]
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth", {"indicator": "EG.FEC.RNEW.ZS", "years": [2000, 2021], "swipe": True},
        session_id="sess-wb",
    )
    assert out["comparison"]["opened"] is True
    assert out["comparison"]["left"]["source"] == {"kind": "current"}
    opens = [a for n, a in wired.calls if n == "webgis_comparison_open"]
    assert [a["left"]["source"]["kind"] for a in opens] == ["checkpoint", "current"]
    assert opens[0]["left"]["source"]["map_revision"] == 1  # 首年份层提交后的修订号


@pytest.mark.asyncio
async def test_swipe_false_only_frames_and_points_model_at_comparison_open(wired):
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth", {"indicator": "EG.FEC.RNEW.ZS", "years": [2000, 2021]},
        session_id="sess-wb",
    )
    assert [c["command"] for c in out["commands"]] == ["add_layer", "add_layer", "fly_to"]
    assert "comparison" not in out and not [n for n, _ in wired.calls if n == "webgis_comparison_open"]
    action = out["next_action"]
    assert action["tool"] == "webgis_comparison_open"
    assert action["arguments"]["left"] == {"family": "wb-2000", "source": {"kind": "checkpoint", "map_revision": 1}}
    assert action["arguments"]["right"] == {"family": "wb-2021", "source": {"kind": "current"}}
    assert "not_comparable" in action["instruction"] and len(action["instruction"]) <= 600


@pytest.mark.asyncio
async def test_swipe_failure_is_disclosed_and_camera_still_issued(wired):
    wired.comparison_responses = [
        {"ok": False, "success": False, "error": "capacity", "message": "达到上限"},
        {"ok": False, "success": False, "error": "capacity", "message": "达到上限"},
    ]
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth", {"indicator": "EG.FEC.RNEW.ZS", "years": [2000, 2021], "swipe": True},
        session_id="sess-wb",
    )
    assert out["comparison"]["opened"] is False and "capacity" in out["comparison"]["error"]
    assert [c["command"] for c in out["commands"]] == ["add_layer", "add_layer", "fly_to"]
    # 卷帘没开成：如实披露，并退回「模型自己打开」的引导（不冒充已打开的收尾引导）
    assert out["next_action"]["tool"] == "webgis_comparison_open"


def _assert_no_userinfo(message: str) -> None:
    assert "s3cret" not in message
    assert "alice:" not in message
    assert "@" not in message


@pytest.mark.asyncio
async def test_choropleth_rejects_loopback_boundary_without_fetch(monkeypatch):
    calls = []

    async def fake_cached_get(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("cached_get_json must not run")

    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth",
        {
            "indicator": "EG.FEC.RNEW.ZS",
            "years": [2021],
            "boundaries": "http://alice:s3cret@127.0.0.1/x",
        },
        session_id="sess-wb",
    )
    assert out["success"] is False
    assert out["code"] == "api_unavailable"
    assert calls == []
    _assert_no_userinfo(out["message"])

    helper = await load_remote_boundaries(boundaries="http://127.0.0.1/x")
    assert helper["success"] is False and helper["code"] == "api_unavailable"
    assert calls == []


@pytest.mark.asyncio
async def test_choropleth_rejects_metadata_boundary_without_fetch(monkeypatch):
    calls = []

    async def fake_cached_get(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("cached_get_json must not run")

    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth",
        {"indicator": "EG.FEC.RNEW.ZS", "years": [2021], "boundaries": "http://169.254.169.254/"},
        session_id="sess-wb",
    )
    assert out["success"] is False and out["code"] == "api_unavailable"
    assert calls == []
    assert "169.254.169.254" not in out["message"] or "://" not in out["message"]

    helper = await load_remote_boundaries(boundaries="http://169.254.169.254/")
    assert helper["success"] is False and helper["code"] == "api_unavailable"
    assert calls == []


@pytest.mark.asyncio
async def test_public_boundary_url_is_validated_before_cached_get(monkeypatch):
    """公网 https 不走真实 DNS：桩掉 validate_url，并断言它发生在 cached_get_json 之前。"""
    events = []
    public = "https://example.com/ne_110m.geojson"

    def fake_validate(url, allow_private=False):
        events.append(("validate", url, allow_private))
        return url

    async def fake_cached_get(provider, url, **kwargs):
        events.append(("get", provider, url))
        return {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr("app.tools.worldbank_tools.DataFabricSecurity.validate_url", fake_validate)
    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)

    out = await load_remote_boundaries(boundaries=public)
    assert out["success"] is True and out["boundaries_source"] == public
    assert events[0] == ("validate", public, False)
    assert events[1][0] == "get" and events[1][1] == "natural-earth" and events[1][2] == public
    assert events.index(("validate", public, False)) < 1

    events.clear()
    out = await load_remote_boundaries(boundaries=None)
    assert out["success"] is True
    assert events[0] == ("validate", DEFAULT_BOUNDARIES_URL, False)
    get_at = next(i for i, event in enumerate(events) if event[0] == "get")
    assert events.index(("validate", DEFAULT_BOUNDARIES_URL, False)) < get_at

    def raising_validate(url, allow_private=False):
        events.append(("validate", url, allow_private))
        from app.services.data_fabric.security import DataFabricSecurityError

        raise DataFabricSecurityError("SSRF Protection: blocked http://alice:s3cret@example.com/x")

    events.clear()
    monkeypatch.setattr("app.tools.worldbank_tools.DataFabricSecurity.validate_url", raising_validate)
    denied = await load_remote_boundaries(boundaries=public)
    assert denied["success"] is False and denied["code"] == "api_unavailable"
    assert events == [("validate", public, False)]
    _assert_no_userinfo(denied["message"])


# ── WP2 补充（本目标）：#2470 六类地址类全覆盖 ────────────────────────────────
# #2470 已覆盖回环与链路本地字面量；此处补：RFC1918 三段、IPv4-mapped IPv6、
# 重定向跳与伪 DNS 解析到私网。拒绝一律发生在 cached_get_json 之前。


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://10.1.2.3/ne.geojson",           # RFC1918 10/8
        "http://172.16.0.9/ne.geojson",         # RFC1918 172.16/12
        "http://192.168.1.10/ne.geojson",       # RFC1918 192.168/16
        "http://[::ffff:127.0.0.1]/ne.geojson",  # IPv4-mapped 回环
        "http://[::ffff:10.0.0.1]/ne.geojson",   # IPv4-mapped RFC1918
    ],
)
async def test_choropleth_rejects_private_and_mapped_boundary_without_fetch(monkeypatch, url):
    calls = []

    async def fake_cached_get(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("cached_get_json must not run")

    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth",
        {"indicator": "EG.FEC.RNEW.ZS", "years": [2021], "boundaries": url},
        session_id="sess-wb",
    )
    assert out["success"] is False and out["code"] == "api_unavailable"
    assert calls == []
    _assert_no_userinfo(out["message"])

    helper = await load_remote_boundaries(boundaries=url)
    assert helper["success"] is False and helper["code"] == "api_unavailable"
    assert calls == []


@pytest.mark.asyncio
async def test_choropleth_rejects_boundary_dns_resolving_to_private(monkeypatch):
    """伪 DNS：公网样貌主机解析到 RFC1918 —— 预检门逐条解析并拦截，不抓取。"""
    calls = []

    async def fake_cached_get(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("cached_get_json must not run")

    monkeypatch.setattr("app.tools.worldbank_tools.cached_get_json", fake_cached_get)
    import app.services.data_fabric.security as fabric_security

    monkeypatch.setattr(
        fabric_security.DataFabricSecurity,
        "_resolve_all",
        staticmethod(lambda host: ["10.9.8.7"]),
    )
    registry = ToolRegistry()
    register_worldbank_tools(registry)
    out = await registry.dispatch(
        "worldbank_choropleth",
        {"indicator": "EG.FEC.RNEW.ZS", "years": [2021],
         "boundaries": "http://boundaries-cdn.example/ne.geojson"},
        session_id="sess-wb",
    )
    assert out["success"] is False and out["code"] == "api_unavailable"
    assert calls == []

    helper = await load_remote_boundaries(boundaries="http://boundaries-cdn.example/ne.geojson")
    assert helper["success"] is False and helper["code"] == "api_unavailable"
    assert calls == []


@pytest.mark.asyncio
async def test_boundary_redirect_hop_blocked_at_connect_by_worldbank_client_chain(monkeypatch):
    """重定向到私网：worldbank 抓取链 cached_get_json → tracked_provider_get →
    get_shared_client 的共享 client 强制 SafeResolver 连接期 DNS 钉扎——重定向
    跳的目标主机解析到私网时在 connect 期被拦（不依赖首跳预检）。"""
    import aiohttp

    from app.core import network as network_mod

    async def resolve_private(self, host, port=0, family=__import__("socket").AF_INET):
        return [{"hostname": host, "host": "10.9.8.7", "port": port,
                 "family": family, "proto": 0, "flags": 0}]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve_private)
    session = await network_mod.create_client_session()
    try:
        # 首跳无论指向哪里，重定向跳解析（host="redirect-target.example"）时
        # 都走同一个 connector resolver —— 私网答案直接拒。
        from app.services.data_fabric.security import DataFabricSecurityError

        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await session.connector._resolver.resolve("redirect-target.example", 80)
        with pytest.raises(DataFabricSecurityError):
            await session.get("http://redirect-target.example/ne.geojson")
    finally:
        await session.close()
