"""qa-classic-gis Open-13：bivariate 产品 → converter 显示链集成钉扎。

成败手：converter 就地写 __biv_class 的特征对象必须与落图数据同源；
paint 须为 match 表达式引用 __biv_class；legend_spec 携带矩阵与双轴标签。
"""
from app.lib.geo_analysis.bivariate_choropleth import bivariate_choropleth_product
from app.services.analysis_cartography_converter import convert_analysis_to_mapspec_layer


def _product():
    feats = []
    for i in range(30):
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 1], [i, 0]]]},
            "properties": {"iso": f"C{i:02d}", "gdp": 1000 + i * 800, "life": 50 + i * 0.8},
        })
    res = bivariate_choropleth_product(
        {"type": "FeatureCollection", "features": feats},
        field_x="gdp", field_y="life", label_x="人均 GDP", label_y="预期寿命",
    )
    assert res.success
    return res.data


def test_converter_produces_bivariate_match_paint_and_legend():
    data = _product()
    layer, inline, warnings = convert_analysis_to_mapspec_layer({
        "geojson": data,
        "type_hint": data["type_hint"],
        "metadata": data["metadata"],
        "legend_spec": data.get("legend_spec"),
    })
    paint = layer.get("paint") or {}
    color = paint.get("color")
    assert isinstance(color, dict) and color.get("method") == "match", f"paint 非 match: {color}"
    assert color.get("field") == "__biv_class"
    spec = layer.get("legend_spec") or layer.get("legendSpec") or {}
    if not spec:
        # legend 可能挂在 layer.legend 或 metadata——任一通道须可达
        spec = (layer.get("metadata") or {}).get("legend_spec") or {}
    assert spec.get("type") == "bivariate", f"legend_spec 非 bivariate: {spec.get('type')}"
    assert spec.get("label_a") == "人均 GDP"
    assert len(spec.get("colors") or []) == 9


def test_features_carry_biv_class_after_conversion():
    data = _product()
    convert_analysis_to_mapspec_layer({
        "geojson": data,
        "type_hint": data["type_hint"],
        "metadata": data["metadata"],
    })
    classified = [f for f in data["features"] if isinstance((f.get("properties") or {}).get("__biv_class"), int)]
    assert len(classified) >= 28, f"落格要素不足: {len(classified)}/30"
