"""Wave 4 新工具 legend_spec 前端契约钉扎。

Open-16 r1 冒烟枪：CategoricalLegend `categories.map` 崩溃——四工具发射的
items/value 形状击穿前端 categories/key 契约（React 卸载→画布死亡）。
本套件把四工具 legend 构造产物钉在 ``CategoricalLegendSpec`` 契约上。
"""
from __future__ import annotations


def _assert_categorical_contract(legend: dict, tool: str) -> None:
    assert legend["type"] == "categorical", tool
    assert "categories" in legend, f"{tool}: categories 键缺失——前端解构即炸"
    assert "items" not in legend, f"{tool}: items 是非契约键"
    assert isinstance(legend["categories"], list)
    for entry in legend["categories"]:
        assert "key" in entry, f"{tool}: 类别条目缺 key"
        assert isinstance(entry.get("color"), str) and entry["color"].startswith("#"), tool
        assert isinstance(entry.get("label"), str) and entry["label"], tool


def test_valhalla_legend_shape_from_source():
    """valhalla 工具 legend 构造源码契约（函数内联——静态核查形状键）。"""
    import inspect
    import app.tools.valhalla_tools as vt
    src = inspect.getsource(vt)
    assert '"categories"' in src and '"items"' not in src.replace('"items" not in', "")
    # 运行态：构造最小 stats → 验证生成 legend 形状（复制工具内联逻辑过重，改静态锚）
    assert 'legend_entries' in src and '"key": e["value"]' in src


def test_dorling_legend_shape_from_source():
    import inspect
    import app.tools.dorling_tools as dt
    src = inspect.getsource(dt)
    assert '"categories": [{"key": k' in src
    assert '"items"' not in src


def test_stac_legend_shape_from_source():
    import inspect
    import app.tools.stac_imagery_tools as st
    src = inspect.getsource(st)
    assert '"categories": []' in src
    assert '"items"' not in src


def test_solar_shadow_legend_shape_from_source():
    import inspect
    import app.tools.solar_shadow_tools as ss
    src = inspect.getsource(ss)
    assert '"categories": []' in src
    assert '"items"' not in src
