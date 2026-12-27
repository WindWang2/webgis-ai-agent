"""qa-classic-gis Open-13 AC1：缺数要素中性灰降级（非透明）。

AC 明示『缺失任一指标的国家优雅降级为中性灰色』。NODATA_DEFAULT (#cccccc)
是系统既有制图约定；bivariate match 投影应消费 legend_spec.nodata 声明，
未声明时保持透明（库哲学：无数据不得画成最低类——灰同样满足）。
"""
from app.lib.cartography.thematic_spec import spec_to_paint
from app.lib.cartography.bivariate import bivariate_legend_spec


def _spec(**extra):
    spec = bivariate_legend_spec(
        "BiPurpleOrange", label_a="GDP", label_b="Life",
        breaks_a=[0, 1000, 5000], breaks_b=[0, 60, 75], n=3,
    )
    spec.update(extra)
    spec["class_field"] = "__biv_class"
    return spec


def test_match_default_is_nodata_gray_when_declared():
    spec = _spec()
    assert isinstance(spec.get("nodata"), dict), "legend_spec 应声明 nodata 灰"
    paint, warnings = spec_to_paint(spec)
    assert paint is not None
    assert paint.get("method") == "match"
    assert paint.get("default") == "#cccccc", f"缺数应中性灰: {paint.get('default')}"


def test_match_default_transparent_when_nodata_undeclared():
    spec = _spec()
    spec.pop("nodata", None)
    paint, _ = spec_to_paint(spec)
    assert paint.get("default") == "rgba(0,0,0,0)"
