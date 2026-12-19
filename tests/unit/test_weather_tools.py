"""weather_tools（公开实时气象：Open-Meteo 风场 + RainViewer 雷达）回归。

不依赖网络：站点归一化、风向→箭头旋转角派生、风速分级图例、瓦片网格 / 范围
数学、RainViewer 官方色表解析与回波图例、工具注册。真实接口在 QA 真机链路
（open_3_r*）验证。
"""
from __future__ import annotations

import math

import pytest

from app.lib.cartography.quantile_breaks import class_breaks, ladder_breaks
from app.lib.public_api_cache import cache_dir, cache_key, clear_memory_cache
from app.services.tool_dispatch_gates import (
    DEFAULT_RASTER_OPACITY,
    _raster_overlay_opacity,
)
from app.tools.layer_authoring import author_layers
from app.tools.registry import ToolRegistry
from app.tools.weather_tools import (
    MAX_POINTS,
    build_meteo_url,
    covering_overlay,
    mosaic_bounds,
    parse_color_table,
    parse_stations,
    pick_frame,
    radar_echo_legend,
    register_weather_tools,
    station_feature,
    station_label_layer,
    tile_bounds,
    tile_grid,
    wind_arrow_layer,
    wind_speed_legend,
)

# RainViewer 官方颜色表（rainviewer_api_colors_table.csv）的真实节选：
# 表头 + 降雨段若干 dBZ + 一行降雪段（同 dBZ 重复出现，须以降雨段为准）。
_OFFICIAL_CSV = """dBZ / RGBA,Black and White,Original,Universal Blue,Titan
-32,#00000000,#00000000,#00000000,#00000000
-10,#63615914,#63615914,#63615914,#63615914
0,#827b6949,#827b6949,#827b6949,#827b6949
15,#2f2f2fff,#9bea8fff,#88ddeeff,#1c47e8ff
20,#343434ff,#58ff42ff,#00a3e0ff,#6e0dc6ff
30,#3e3e3eff,#4793f9ff,#005588ff,#c06487ff
35,#434343ff,#0c59ffff,#ffee00ff,#d2883bff
40,#484848ff,#6153c1ff,#ffaa00ff,#fac431ff
50,#525252ff,#ff3f35ff,#c10000ff,#fe9a58ff
60,#5c5c5cff,#ffeb0aff,#ff77ffff,#fd341cff
45,#4d4d4dff,#ff93a3ff,#ff4400ff,#fefb02ff
50,#525252ff,#ff3f35ff,#c10000ff,#fe9a58ff
55,#575757ff,#c20511ff,#ffaaffff,#fe5f05ff
60,#5c5c5cff,#ffeb0aff,#ff77ffff,#fd341cff
20,#b4b4b4ff,#6fdfffff,#7fbfffff,#7fbfffff
"""


# ─── 站点归一化 ─────────────────────────────────────────────────────────────


def test_parse_stations_coordinates_names_and_grid():
    stations, err = parse_stations(
        [{"name": "Tokyo", "lat": 35.68, "lon": 139.69}, "Seoul", {"latitude": 39.9, "longitude": 116.4}],
        None, None,
    )
    assert err is None
    assert [s["name"] for s in stations] == ["Tokyo", "Seoul", ""]
    assert stations[0]["lat"] == 35.68 and stations[0]["lon"] == 139.69
    assert stations[1]["lat"] is None  # 纯地名：留待 geocode
    assert stations[2]["lat"] == 39.9 and stations[2]["lon"] == 116.4

    grid, err = parse_stations(None, [100.0, 20.0, 110.0, 30.0], 5.0)
    assert err is None
    assert len(grid) == 9  # 3×3（含两端）
    assert grid[0] == {"name": "100.0E 20.0N", "lat": 20.0, "lon": 100.0, "grid": True}


@pytest.mark.parametrize(
    "points,bbox,step",
    [
        (None, None, None),
        ([{"name": "x", "lat": 95.0, "lon": 0.0}], None, None),  # 纬度越界
        (None, [0.0, 30.0, 10.0, 20.0], 5.0),  # 南纬 > 北纬
        (None, [0.0, 20.0, 10.0, 30.0], 0.0),  # 步长非正
        ([{"name": f"p{i}", "lat": 1.0, "lon": 2.0} for i in range(MAX_POINTS + 1)], None, None),
    ],
)
def test_parse_stations_rejects_invalid_inputs(points, bbox, step):
    stations, err = parse_stations(points, bbox, step)
    assert stations == [] and err


def test_parse_stations_grid_wraps_antimeridian():
    grid, err = parse_stations(None, [175.0, -5.0, -175.0, 0.0], 5.0)
    assert err is None
    lons = [s["lon"] for s in grid]
    assert lons[0] == 175.0 and lons[2] == 185.0  # 东界 +360° 归一
    assert grid[2]["name"].startswith("-175.0E")


# ─── 风向派生与图层 ─────────────────────────────────────────────────────────


def test_station_feature_wind_from_direction_becomes_to_bearing():
    feature = station_feature(0, {"name": "Tokyo", "lat": 35.68, "lon": 139.69}, {
        "temperature_2m": 12.34, "wind_speed_10m": 5.6, "wind_direction_10m": 90.0,
        "wind_gusts_10m": 9.0, "weather_code": 3,
    }, "kmh")
    assert feature["geometry"] == {"type": "Point", "coordinates": [139.69, 35.68]}
    props = feature["properties"]
    # 气象风向是「来向」：东风（90°）吹向正西（270°）；右向字形再 −90° → 180°。
    assert props["wind_bearing_to"] == 270.0
    assert props["arrow_rotation_deg"] == 180.0
    assert props["wind_speed_10m"] == 5.6 and props["wind_speed_unit"] == "kmh"
    assert props["label_text"] == "Tokyo 12.3°C 6km/h"  # 注记用图面单位（kmh → km/h）
    # 缺风向 → 旋转角 0（不编造方向）
    calm = station_feature(1, {"name": "x", "lat": 1, "lon": 2}, {"wind_speed_10m": 0.4}, "kmh")
    assert calm["properties"]["wind_bearing_to"] is None
    assert calm["properties"]["arrow_rotation_deg"] == 0.0


def test_wind_speed_legend_graduated_with_increasing_breaks():
    legend = wind_speed_legend([2, 4, 6, 8, 10, 12, 14, 16, 18, 20], "kmh", k=4)
    assert legend["type"] == "graduated" and legend["field"] == "wind_speed_10m"
    breaks = legend["breaks"]
    assert len(breaks) == 5 and all(b > a for a, b in zip(breaks, breaks[1:]))
    assert breaks[0] == 2 and breaks[-1] == 20
    assert len(legend["palette_colors"]) == 4 and len(legend["labels"]) == 4
    flat = wind_speed_legend([3.0, 3.0], "ms")
    assert flat["breaks"] == [3.0, 4.0]  # 单级退化域：不崩、不产生重复断点
    assert wind_speed_legend([None, "x"], "ms") is None


def test_wind_speed_legend_breaks_are_strictly_increasing_for_few_stations():
    # 3 个站点：类数自适应为 2，断点不得重合（MapSpec step stops 硬性要求）
    legend = wind_speed_legend([4.6, 6.6, 11.9], "kmh", k=5)
    assert legend["unit"] == "km/h" and legend["title"] == "风速 (km/h)"
    breaks = legend["breaks"]
    assert all(b > a for a, b in zip(breaks, breaks[1:]))
    assert len(legend["palette_colors"]) == len(breaks) - 1 == len(legend["labels"])
    many_ties = wind_speed_legend([4.6, 4.6, 4.6, 11.9], "kmh", k=5)["breaks"]
    assert all(b > a for a, b in zip(many_ties, many_ties[1:]))


def test_wind_arrow_layer_rotates_by_field_and_colors_by_legend():
    legend = wind_speed_legend([1, 5, 9], "kmh", k=2)
    layer = wind_arrow_layer("wind-arrows", legend, "▶", 24)
    assert layer["type"] == "symbol" and layer["legend_spec"] is legend
    layout = layer["layout"]
    assert layout["text-field"] == "▶" and layout["text-size"] == 24
    assert layout["text-rotate"] == ["coalesce", ["get", "arrow_rotation_deg"], 0]
    assert layout["text-rotation-alignment"] == "map"
    assert layout["text-keep-upright"] is False
    # 文字色 = legend_spec 的唯一投影（paint 与图例同源）
    assert layer["paint"]["color"]["method"] == "step"
    assert layer["paint"]["color"]["field"] == "wind_speed_10m"
    assert layer["paint"]["strokeColor"] == "#ffffff"


def test_station_label_layer_uses_label_contract():
    layer = station_label_layer("weather-stations")
    assert layer["type"] == "circle"
    assert layer["label"]["field"] == "label_text"


# ─── 瓦片数学 ───────────────────────────────────────────────────────────────


def test_tile_grid_picks_largest_zoom_within_tile_budget():
    z, x0, x1, y0, y1 = tile_grid([95.0, 15.0, 150.0, 50.0], 5, 36)
    assert z == 5 and (x1 - x0 + 1) * (y1 - y0 + 1) == 30 <= 36
    # 更大范围：zoom 自动下调，瓦片数仍不超上限
    z2, a0, a1, b0, b1 = tile_grid([-20.0, 30.0, 40.0, 70.0], 6, 36)
    assert z2 < 6 and (a1 - a0 + 1) * (b1 - b0 + 1) <= 36


def test_tile_and_mosaic_bounds_are_consistent():
    w, s, e, n = tile_bounds(0, 0, 1)
    assert w == -180.0 and e == 0.0 and math.isclose(n, 85.05112878, abs_tol=1e-6)
    assert math.isclose(s, 0.0, abs_tol=1e-9)
    mw, ms, me, mn = mosaic_bounds(1, 0, 1, 0, 1)
    assert [mw, me] == [-180.0, 180.0] and math.isclose(mn, 85.05112878, abs_tol=1e-6)
    assert ms < -85.0


def test_pick_frame_by_offset():
    meta = {"radar": {"past": [{"time": 100, "path": "/a"}, {"time": 200, "path": "/b"}],
                     "nowcast": [{"time": 300, "path": "/c"}]}}
    assert pick_frame(meta, 0)["path"] == "/b" and pick_frame(meta, 0)["kind"] == "past"
    assert pick_frame(meta, -2)["path"] == "/a"
    assert pick_frame(meta, 15)["path"] == "/c" and pick_frame(meta, 15)["kind"] == "nowcast"
    assert pick_frame({"radar": {"past": [], "nowcast": []}}, 0) is None


# ─── RainViewer 官方色表 → 回波图例 ──────────────────────────────────────────


def test_parse_color_table_keeps_rain_section_colors():
    table = parse_color_table(_OFFICIAL_CSV)
    assert table[20] == "#00a3e0"  # 降雨段优先（降雪段的 #7fbfff 不覆盖）
    assert table[-10] == "#636159"  # 弱回波半透明色保留 RGB
    assert -32 not in table  # 全透明 = 无回波，不进图例
    assert 21 not in table
    assert parse_color_table("garbage") == {}


def test_radar_echo_legend_uses_official_colors_only():
    legend = radar_echo_legend(parse_color_table(_OFFICIAL_CSV))
    assert legend["type"] == "categorical" and legend["field"] == "dBZ"
    labels = [c["label"] for c in legend["categories"]]
    assert labels[0] == "<15 dBZ" and "15–24 dBZ" in labels
    assert "35–44 dBZ" in labels and labels[-1] == "≥55 dBZ"
    colors = {c["label"]: c["color"] for c in legend["categories"]}
    assert colors["35–44 dBZ"] == "#ffaa00"  # 类色 = 官方表在区间中值（40 dBZ）的色
    assert radar_echo_legend({}) is None  # 无官方表 → 不编造图例


def test_class_breaks_degenerate_domains():
    assert class_breaks([3.0, 3.0], 5) == [3.0, 4.0]
    assert class_breaks([1.0, 2.0], 5) == [1.0, 2.0]


def test_covering_overlay_requires_same_frame_zoom_and_containment():
    entries = [
        {"frame_epoch": 100, "zoom": 5, "bounds": [90.0, 11.18, 157.5, 55.78], "frame": "t"},
        {"frame_epoch": 99, "zoom": 6, "bounds": [90.0, 11.18, 157.5, 55.78], "frame": "old"},
    ]
    # 同帧 + zoom 不低于请求 + 范围包含 → 命中（子区域重复调用不再叠加）
    hit = covering_overlay(entries, 100, 5, [118.0, 26.0, 122.0, 30.0])
    assert hit is not None and hit["zoom"] == 5
    assert covering_overlay(entries, 100, 4, [95.0, 15.0, 150.0, 50.0]) is not None
    # 请求更高 zoom / 另一帧 / 超出已覆盖范围 → 不命中
    assert covering_overlay(entries, 100, 6, [118.0, 26.0, 122.0, 30.0]) is None
    assert covering_overlay(entries, 101, 5, [118.0, 26.0, 122.0, 30.0]) is None
    assert covering_overlay(entries, 100, 5, [80.0, 26.0, 122.0, 30.0]) is None
    assert covering_overlay([], 100, 5, [118.0, 26.0, 122.0, 30.0]) is None


def test_build_meteo_url_multi_point():
    url = build_meteo_url([35.68, 37.57], [139.69, 126.98], "kmh")
    assert url.startswith("https://api.open-meteo.com/v1/forecast?latitude=35.6800,37.5700")
    assert "longitude=139.6900,126.9800" in url
    assert "current=temperature_2m" in url and "wind_direction_10m" in url
    assert url.endswith("wind_speed_unit=kmh")


# ─── 注册 / 缓存 / 授权缝 ───────────────────────────────────────────────────


def test_weather_tools_registered():
    reg = ToolRegistry()
    register_weather_tools(reg)
    for name in ("weather_current_points", "weather_radar_overlay"):
        assert reg.descriptor(name) is not None, name


def test_raster_overlay_opacity_clamped():
    assert _raster_overlay_opacity({}) == DEFAULT_RASTER_OPACITY
    assert _raster_overlay_opacity({"raster_opacity": 0.55}) == 0.55
    assert _raster_overlay_opacity({"raster_opacity": 0}) == 0.05
    assert _raster_overlay_opacity({"raster_opacity": 3}) == 1.0
    assert _raster_overlay_opacity({"raster_opacity": True}) == DEFAULT_RASTER_OPACITY


def test_public_api_cache_key_and_env_dir(monkeypatch):
    monkeypatch.delenv("PUBLIC_API_CACHE_DIR", raising=False)
    assert cache_dir() is None
    assert cache_key("osrm", "https://x/y") .startswith("osrm_")
    assert cache_key("osrm", "a") != cache_key("osrm", "b")
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", "/tmp/x")
    assert str(cache_dir()) == "/tmp/x"
    clear_memory_cache()


@pytest.mark.asyncio
async def test_author_layers_without_session_or_registry_reports_failure():
    out = await author_layers(None, [{"role": "r", "layer": {"id": "l"}, "source_data": None}])
    assert out["success"] is False and out["layers"] == []
    assert "session_id" in out["failures"][0]["error"]


# ─── 抓取面积预算自报（守护网关挂载点）─────────────────────────────────────

_EAST_ASIA_BBOX = [93.3, 24.5, 139.5, 52.5]  # ≈ 1.27e7 km²，远超全局 25 万 km² 预算


def test_bbox_budget_overrides_accessor():
    """参数自报预算：None = 不设面积上限，有限正数 = 该预算；非法值视为未声明。"""
    from typing import Optional as Opt

    from pydantic import BaseModel, Field

    from app.tools.param_extras import tool_bbox_budget_overrides

    class _Args(BaseModel):
        bbox: Opt[list] = Field(default=None, json_schema_extra={"bbox_budget_km2": 2_000_000})
        extent: Opt[list] = Field(default=None, json_schema_extra={"bbox_budget_km2": None})
        bad_neg: Opt[list] = Field(default=None, json_schema_extra={"bbox_budget_km2": -1})
        bad_bool: Opt[list] = Field(default=None, json_schema_extra={"bbox_budget_km2": True})
        bounds: Opt[list] = None

    reg = ToolRegistry()
    register_weather_tools(reg)

    async def _probe(bbox=None, extent=None, bad_neg=None, bad_bool=None, bounds=None):
        return {"success": True}

    reg.register("probe_budget", "probe", _probe, args_model=_Args)
    assert tool_bbox_budget_overrides(reg, "probe_budget") == {"bbox": 2_000_000.0, "extent": None}
    assert tool_bbox_budget_overrides(reg, "weather_radar_overlay") == {"bbox": None}
    assert tool_bbox_budget_overrides(reg, "weather_current_points") == {"bbox": None}
    assert tool_bbox_budget_overrides(reg, "missing_tool") == {}
    assert tool_bbox_budget_overrides(object(), "weather_radar_overlay") == {}


def test_radar_bbox_passes_guardrail_with_self_declared_budget(monkeypatch):
    """雷达瓦片数由 max_tiles 封顶、抓取成本与面积无关：东亚级 bbox 整幅一次放行
    （此前首个请求被 BBOX_AREA_BUDGET_EXCEEDED 拦截并提示缩小范围，模型据此把
    区域拆成多块反复叠加）。"""
    from app.services.spatial_guardrails.guardrail_middleware import get_guardrails
    from app.tools.param_extras import tool_bbox_budget_overrides

    monkeypatch.setenv("SPATIAL_GUARDRAILS", "1")
    reg = ToolRegistry()
    register_weather_tools(reg)
    guard = get_guardrails()
    verdict = guard.check_tool_args(
        "weather_radar_overlay", {"bbox": _EAST_ASIA_BBOX}, network_fetch=True,
        bbox_budgets=tool_bbox_budget_overrides(reg, "weather_radar_overlay"),
    )
    assert verdict.passed, verdict.to_dict()
    # 未带自报预算时仍按全局默认拦截（默认防线不变）
    default = guard.check_tool_args("weather_radar_overlay", {"bbox": _EAST_ASIA_BBOX}, network_fetch=True)
    assert default.blocking()[0].code == "BBOX_AREA_BUDGET_EXCEEDED"


def test_class_breaks_ladder_fallback_for_heavy_tailed_counts():
    """重尾计数（大量并列 1/2 + 少数极值）：分位断点因并列只剩 2 类时退回
    1-2-5 阶梯断点——严格递增且不少于 3 类（蜂窝柱颜色才有梯度）。"""
    counts = sorted([1] * 40 + [2] * 20 + [3, 5, 6, 8, 9, 12, 30, 89])
    breaks = class_breaks(counts, 5)
    assert len(breaks) - 1 >= 4
    assert all(b > a for a, b in zip(breaks, breaks[1:]))
    assert breaks[0] == 1 and breaks[-1] == 89
    assert breaks == [1.0, 2.0, 5.0, 20.0, 50.0, 89.0]  # 对数刻度上近似等距的阶梯值
    # Open-4 r2 的真实分布（117 格：大量 1–2、极值 258）：分位只剩 3 类 → 阶梯补足 5 类
    heavy = class_breaks(sorted([1] * 50 + [2] * 20 + [3] * 8 + [4, 5, 6, 8, 9, 12, 15, 20, 25, 30, 45, 60, 80, 120, 180, 258]), 5)
    assert heavy == [1.0, 2.0, 10.0, 20.0, 100.0, 258.0]
    # 正常分布的数据不受影响（仍为分位断点：等距样本 → 等距断点）
    even = class_breaks([float(i) for i in range(1, 101)], 5)
    assert len(even) == 6 and even[1] - even[0] == 20 and even[-1] == 100
    # 下界为 0 时刻度不向 0 挤：取靠近上界的阶梯值
    assert ladder_breaks(0.0, 97.9, 5) == [0.0, 5.0, 10.0, 20.0, 50.0, 97.9]


# ── WP4 出站收口（2026-12-19）：雷达瓦片 URL 的 SSRF 预检门 ─────────────────
# 瓦片 URL 的 host 取自 RainViewer 元数据应答（服务端可控），_fetch_png 在
# 抓取前过 validate_url（与 worldbank boundaries 同口径）。


def _stub_health_tracking(monkeypatch, wt):
    errors = []

    async def record_error(provider, exc=None):
        errors.append((provider, exc))
        return True

    async def record_attempt(provider):
        raise AssertionError("attempt must not be recorded before the SSRF gate")

    monkeypatch.setattr(wt.health_tracker, "record_error", record_error)
    monkeypatch.setattr(wt.health_tracker, "record_attempt", record_attempt)
    return errors


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/v2/256/1/1/1/2/1_1.png",  # 云元数据
        "http://127.0.0.1/tile.png",  # 回环
        "http://10.1.2.3/tile.png",  # RFC1918
        "http://192.168.0.7/tile.png",  # RFC1918
        "http://[::ffff:127.0.0.1]/tile.png",  # IPv4-mapped
    ],
)
async def test_fetch_png_rejects_private_tile_url_without_client(monkeypatch, url):
    from app.tools import weather_tools as wt

    async def boom(*args, **kwargs):
        raise AssertionError("get_shared_client must not be called")

    monkeypatch.setattr("app.core.network.get_shared_client", boom)
    errors = _stub_health_tracking(monkeypatch, wt)
    assert await wt._fetch_png(url) is None
    assert errors and errors[0][0] == "rainviewer"


@pytest.mark.asyncio
async def test_fetch_png_rejects_tile_dns_resolving_to_private(monkeypatch):
    """伪 DNS：元数据给回的瓦片 host 公网样貌、解析到私网 → 预检拒绝，不抓取。"""
    import app.services.data_fabric.security as fabric_security
    from app.tools import weather_tools as wt

    monkeypatch.setattr(
        fabric_security.DataFabricSecurity,
        "_resolve_all",
        staticmethod(lambda host: ["10.0.0.9"]),
    )

    async def boom(*args, **kwargs):
        raise AssertionError("get_shared_client must not be called")

    monkeypatch.setattr("app.core.network.get_shared_client", boom)
    errors = _stub_health_tracking(monkeypatch, wt)
    assert await wt._fetch_png("https://tiles-cdn.example.com/v2/256/1/1/1/2/1_1.png") is None
    assert errors and errors[0][0] == "rainviewer"
