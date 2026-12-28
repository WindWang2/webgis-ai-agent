"""component options.props 嵌套拍平（QA-25 Case-12 根因修复）。

ABI 的 props_schema 命名诱导 LLM 把滑块键裹进 options.props——而前端
parseSliderOptions 等渲染器一律读平铺键，嵌套即「重算绑定未配置」死滑块
且 validate_props 不拒未声明键、零反馈穿透。mutate_component 写边界拍平。
"""

from app.services.gis_harness.components import _flatten_nested_props


def test_props_nesting_flattened():
    opts = {"props": {"paramKey": "eps_m", "min": 100, "tool": "spatial_cluster"}}
    out, flattened = _flatten_nested_props(dict(opts))
    assert flattened is True
    assert "props" not in out
    assert out["paramKey"] == "eps_m"
    assert out["min"] == 100


def test_toplevel_keys_win_over_props():
    opts = {"props": {"paramKey": "wrong"}, "paramKey": "eps_m"}
    out, flattened = _flatten_nested_props(dict(opts))
    assert flattened is True
    assert out["paramKey"] == "eps_m"


def test_no_props_untouched():
    opts = {"paramKey": "eps_m", "min": 100}
    out, flattened = _flatten_nested_props(dict(opts))
    assert flattened is False
    assert out == opts


def test_non_dict_props_untouched():
    """props 非 dict（字符串等）不拍平——诚实保留原样不猜测。"""
    opts = {"props": "abc", "x": 1}
    out, flattened = _flatten_nested_props(dict(opts))
    assert flattened is False
    assert out["props"] == "abc"
