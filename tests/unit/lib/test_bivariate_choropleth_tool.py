"""qa-classic-gis Open-13：bivariate_choropleth 工具——双变量显示契约发射。

converter 的 bivariate_choropleth 通道（分类+legend+paint）早已就绪但无
agent 面向工具——type_hint/metadata 契约无从落地。本测试钉扎工具输出契约：
type_hint + metadata(field_a/field_b/n/matrix/labels) + 缺数统计披露。
"""
from app.lib.geo_analysis.bivariate_choropleth import bivariate_choropleth_product


def _countries():
    feats = []
    for i in range(30):
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 1], [i, 0]]]},
            "properties": {"iso": f"C{i:02d}", "gdp": 1000 + i * 800, "life": 50 + i * 0.8},
        })
    # 两个缺数要素（gdp None / life 缺失键）
    feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[40, 0], [41, 0], [41, 1], [40, 1], [40, 0]]]},
                  "properties": {"iso": "C98", "gdp": None, "life": 60}})
    feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[42, 0], [43, 0], [43, 1], [42, 1], [42, 0]]]},
                  "properties": {"iso": "C99", "gdp": 5000}})
    return {"type": "FeatureCollection", "features": feats}


def test_output_carries_bivariate_type_hint_and_metadata_contract():
    res = bivariate_choropleth_product(
        _countries(), field_x="gdp", field_y="life",
        label_x="人均 GDP", label_y="预期寿命",
    )
    assert res.success, res.summary
    data = res.data
    assert data.get("type_hint") == "bivariate_choropleth"
    meta = data.get("metadata") or {}
    assert meta.get("field_a") == "gdp" and meta.get("field_b") == "life"
    assert meta.get("label_a") == "人均 GDP" and meta.get("label_b") == "预期寿命"
    assert int(meta.get("n") or 0) == 3
    assert meta.get("matrix")


def test_missing_data_disclosed_in_metadata():
    """AC1：缺失任一指标须优雅降级——缺数计数进 metadata 披露。"""
    res = bivariate_choropleth_product(_countries(), field_x="gdp", field_y="life")
    assert res.success
    meta = res.data["metadata"]
    assert meta.get("missing_count") == 2
    assert meta.get("total_count") == 32


def test_fields_must_differ_and_exist():
    res = bivariate_choropleth_product(_countries(), field_x="gdp", field_y="gdp")
    assert not res.success
    res2 = bivariate_choropleth_product(_countries(), field_x="gdp", field_y="nonexistent")
    assert not res2.success


def test_rotate_palette_never_rewrites_bivariate_structural_colors():
    """Open-13 r3 冒烟枪：selfheal rotate_palette 把双变量混色阵换成
    Set1——低对比误报驱动的色带轮换对位结构性色阵是语义全毁。
    与 visual_healer 修复同纪律：位阵色值不可按 ramp 轮换。"""
    from app.lib.cartography.selfheal_actions import build_presentation_commit
    from app.lib.cartography.selfheal_actions import SelfHealActionSpec
    layer = {
        "id": "l1",
        "legend_spec": {
            "type": "bivariate", "matrix": "BiPurpleOrange",
            "colors": ["#e8e8f0", "#cac2e0", "#ac9ad0",
                        "#f0d9c8", "#cfb0a8", "#b08888",
                        "#f8c0a0", "#d49a78", "#b07050"],
            "n": 3, "label_a": "A", "label_b": "B",
            "breaks_a": [1, 2, 3], "breaks_b": [4, 5, 6],
        },
        "paint": {"fill-color": {"method": "match", "cases": [["0", "#e8e8f0"]]}},
    }
    spec = type("S", (), {"surface": "desired_state", "action_id": "rotate_palette"})()
    out = build_presentation_commit(spec, layer=layer)
    assert out is None, "rotate_palette must honestly refuse bivariate structural color arrays"


def test_rotate_palette_still_works_for_graduated():
    """对照：graduated ramp 轮换保持可用。"""
    from app.lib.cartography.selfheal_actions import build_presentation_commit
    layer = {
        "id": "l1",
        "legend_spec": {
            "type": "graduated", "palette": "Blues",
            "palette_colors": ["#deebf7", "#9ecae1", "#3182bd"],
        },
        "paint": {"fill-color": {"method": "step", "stops": []}},
    }
    spec = type("S", (), {"surface": "desired_state", "action_id": "rotate_palette"})()
    out = build_presentation_commit(spec, layer=layer)
    assert out is not None
