"""stac_imagery_tools（OGC STAC 遥感目录检索+足迹+快视叠加）回归。

不依赖网络：GET /search URL 构造、items 归一化（云量过滤/排序/footprint FC）、
快视叠加载荷（bbox→四角坐标契约）、参数校验。真实链路在 QA 真机（open_18_r*）验证。
"""
from __future__ import annotations

import pytest

from app.tools.stac_imagery_tools import (
    build_stac_search_url,
    normalize_stac_items,
    footprint_fc,
    quicklook_overlay_payload,
    register_stac_imagery_tools,
)
from app.tools.registry import ToolRegistry


def test_build_stac_search_url_params():
    url = build_stac_search_url(bbox=[-122.55, 37.6, -122.3, 37.85], days=90, limit=20)
    assert url.startswith("https://earth-search.aws.element84.com/v1/search?")
    assert "collections=sentinel-2-l2a" in url
    assert "bbox=-122.55" in url and "limit=20" in url
    assert "datetime=" in url and "%2F" in url or "/" in url  # range with slash


def test_build_stac_search_url_validation():
    with pytest.raises(ValueError):
        build_stac_search_url(bbox=[1, 2, 3], days=90, limit=20)  # 非四元
    with pytest.raises(ValueError):
        build_stac_search_url(bbox=[-122.55, 37.6, -122.3, 37.85], days=0, limit=20)  # days<=0
    with pytest.raises(ValueError):
        build_stac_search_url(bbox=[-122.55, 37.6, -122.3, 37.85], days=90, limit=0)


def _raw_items():
    def item(i, cloud, dt, lon0=-122.5, lat0=37.7):
        return {
            "id": f"S2B_10SEG_20251{i:03d}_0_L2A",
            "type": "Feature",
            "bbox": [lon0, lat0, lon0 + 0.2, lat0 + 0.2],
            "geometry": {"type": "Polygon", "coordinates": [[
                [lon0, lat0], [lon0 + 0.2, lat0], [lon0 + 0.2, lat0 + 0.2], [lon0, lat0 + 0.2], [lon0, lat0],
            ]]},
            "properties": {"datetime": dt, "eo:cloud_cover": cloud},
            "assets": {
                "thumbnail": {"href": f"https://sentinel-cogs.s3.us-west-2.amazonaws.com/preview{i}.jpg"},
                "visual": {"href": f"https://sentinel-cogs.s3.us-west-2.amazonaws.com/visual{i}.tif"},
            },
        }
    return [
        item(1, 45.0, "2025-12-01T00:00:00Z"),
        item(2, 8.5, "2025-12-10T00:00:00Z"),
        item(3, 92.0, "2025-12-19T00:00:00Z"),
        item(4, 3.2, "2025-11-20T00:00:00Z"),
    ]


def test_normalize_stac_items_cloud_filter_and_sort():
    items = normalize_stac_items(_raw_items(), max_cloud=100.0)
    assert len(items) == 4
    # 默认按日期降序
    assert items[0]["datetime"] >= items[-1]["datetime"]
    filtered = normalize_stac_items(_raw_items(), max_cloud=15.0)
    assert len(filtered) == 2
    assert all(it["cloud_cover"] <= 15.0 for it in filtered)
    # 字段齐备
    it = filtered[0]
    assert it["id"] and it["thumbnail_url"].endswith(".jpg")
    assert isinstance(it["bbox"], list) and len(it["bbox"]) == 4
    assert it["geometry"]["type"] == "Polygon"


def test_normalize_stac_items_drops_broken():
    raw = _raw_items()
    raw.append({"id": "broken-no-geom", "properties": {"datetime": "2025-12-01T00:00:00Z", "eo:cloud_cover": 1.0}})
    raw.append("garbage")
    items = normalize_stac_items(raw, max_cloud=100.0)
    assert len(items) == 4


def test_footprint_fc_carries_metadata():
    items = normalize_stac_items(_raw_items(), max_cloud=100.0)
    fc = footprint_fc(items)
    assert len(fc["features"]) == 4
    p = fc["features"][0]["properties"]
    assert p["item_id"] and p["cloud_cover"] is not None and p["datetime"]
    assert p["thumbnail_url"]


def test_quicklook_overlay_payload_corners():
    items = normalize_stac_items(_raw_items(), max_cloud=100.0)
    best = min(items, key=lambda it: it["cloud_cover"])
    ov = quicklook_overlay_payload(best)
    assert ov["image_url"].endswith(".jpg")
    # bbox → 四角坐标契约（左上/右上/右下/左下）——add_raster_layer 同构
    coords = ov["coordinates"]
    assert len(coords) == 4
    w, s, e, n = best["bbox"]
    assert coords[0] == [w, n] and coords[1] == [e, n] and coords[2] == [e, s] and coords[3] == [w, s]
    assert 0.0 < ov["opacity"] <= 1.0


def test_register_stac_imagery_tools():
    reg = ToolRegistry()
    register_stac_imagery_tools(reg)
    assert reg.has("stac_imagery_search")


# ─── ui_actions 云量滑块（ADR-0194 histogram_slider 复用）───────────────

def test_cloud_histogram_widget_emitted_with_real_bins():
    """目录条目 → histogram_slider mount_widget：bins 真实分布、单位 %、
    breaks 初始为过滤上限。"""
    from app.tools.stac_imagery_tools import build_cloud_slider_actions
    items = [
        {"id": "a", "cloud_cover": 5.0},
        {"id": "b", "cloud_cover": 15.0},
        {"id": "c", "cloud_cover": 25.0},
        {"id": "d", "cloud_cover": 55.0},
        {"id": "e", "cloud_cover": 85.0},
    ]
    actions = build_cloud_slider_actions(items, max_cloud=40.0)
    assert len(actions) == 1
    w = actions[0]["widget"]
    assert actions[0]["action"] == "mount_widget"
    assert w["kind"] == "histogram_slider"
    p = w["payload"]
    assert p["field"] == "eo:cloud_cover"
    assert p["min"] == 0 and p["max"] == 100
    assert p["unit"] == "%"
    assert p["breaks"] == [40.0]
    # bins 覆盖全量程且计数与真实分布一致
    total = sum(b["count"] for b in p["bins"])
    assert total == 5
    assert all(b["hi"] > b["lo"] for b in p["bins"])


def test_cloud_histogram_widget_empty_items_no_action():
    from app.tools.stac_imagery_tools import build_cloud_slider_actions
    assert build_cloud_slider_actions([], max_cloud=40.0) == []


def test_cloud_histogram_title_carries_place():
    from app.tools.stac_imagery_tools import build_cloud_slider_actions
    items = [{"id": "a", "cloud_cover": 5.0}]
    actions = build_cloud_slider_actions(items, max_cloud=30.0, place_label="旧金山湾区")
    assert "旧金山湾区" in actions[0]["widget"]["title"]
