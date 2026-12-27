"""qa-classic-gis Open-12：idw_contours 显示契约——镜像 kde_contours 生产范式。

r2 实证：混几何 FC 无 type_hint/legend_spec → converter 落默认蓝 #3b82f6
平铺（蓝灾），agent 被迫 python 拆分+create_thematic_map 重修，原始层
滞留成双倍覆盖。修：输出携带 type_hint/legend_spec/metadata.isoline。
"""
from app.lib.geo_analysis.interpolation import idw_contours


def _samples():
    feats = []
    import random
    random.seed(7)
    for i in range(12):
        lon = 120.0 + (i % 4) * 0.5
        lat = 31.0 + (i // 4) * 0.5
        # 南高北低的自然梯度 + 噪声
        v = 40 - (lat - 31.0) * 15 + random.uniform(-2, 2)
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"pm25": round(v, 1), "name": f"c{i}"},
        })
    return {"type": "FeatureCollection", "features": feats}


def test_output_carries_isoline_type_hint():
    res = idw_contours(_samples(), "pm25", levels=5, mode="filled_bands")
    assert res.success, res.summary
    assert res.data.get("type_hint") == "isoline_contour"


def test_output_carries_continuous_legend_spec_on_value():
    res = idw_contours(_samples(), "pm25", levels=5, mode="filled_bands")
    assert res.success
    spec = res.data.get("legend_spec")
    assert spec is not None, "legend_spec 缺失——converter 将落默认蓝平铺"
    # continuous 谱带投影到 value 字段（线与带共有属性）
    assert spec.get("field") == "value"


def test_output_carries_isoline_metadata_envelope():
    res = idw_contours(_samples(), "pm25", levels=5, mode="lines")
    assert res.success
    iso = (res.data.get("metadata") or {}).get("isoline")
    assert iso is not None
    assert iso.get("model") == "isoline_contour"
    assert isinstance(iso.get("levels"), list) and iso["levels"]


def test_default_mode_is_filled_bands_single_family():
    """缺省调用应产出单几何族（带）——混几何单层的显示编译必然半残。"""
    res = idw_contours(_samples(), "pm25", levels=5)
    assert res.success
    kinds = {f["properties"]["layer_kind"] for f in res.data["features"]}
    assert kinds == {"contour_band"}, f"缺省模式产出混族: {kinds}"
