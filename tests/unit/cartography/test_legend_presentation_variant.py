"""图例族的 presentation（大字演示）变体（视觉闭环 QA Case 8）。

缺口：标题早有 presentation 变体（24px 大字），图例却没有 —— 面向老年 /
低视力观众的「大字号专题图」只能放大标题，图例仍是 10px。变体名与标题
保持同一词表，Agent 在组件目录里按同一个词选到放大版图例。
"""
import pytest

from app.lib.cartography.component_registry import get_component_registry
from app.lib.cartography.component_templates import get_component_template_registry
from app.lib.cartography.design_system import (
    resolve_component_requirement,
    validate_design_system,
)


@pytest.mark.parametrize(
    "component_type,template_id",
    [("legend", "legend/presentation"), ("categorical_legend", "categorical-legend/presentation")],
)
def test_presentation_variant_is_declared_and_templated(component_type, template_id):
    desc = get_component_registry().get_by_type(component_type)
    assert desc is not None and "presentation" in desc.variants
    tpl = get_component_template_registry().get(template_id)
    assert tpl is not None
    assert tpl.variant == "presentation"
    assert tpl.component_type == component_type
    assert tpl.category == desc.category
    # 大字：不小于工作台最大字号档（15px）
    assert float(str(tpl.default_style["fontSize"]).rstrip("px")) >= 15


def test_title_and_legends_share_the_presentation_variant_name():
    reg = get_component_registry()
    for component_type in ("title", "legend", "categorical_legend"):
        assert "presentation" in reg.get_by_type(component_type).variants, component_type


def test_presentation_legend_resolves_through_the_design_system():
    for component_type in ("legend", "categorical_legend"):
        req = resolve_component_requirement(component_type, "presentation")
        assert req is not None, component_type
        assert req.variant == "presentation"


def test_registries_stay_valid_with_the_new_variant():
    assert get_component_template_registry().validate() == []
    assert validate_design_system() == []


def test_default_variants_are_untouched():
    reg = get_component_registry()
    assert reg.get_by_type("legend").default_variant == "academic"
    assert reg.get_by_type("categorical_legend").default_variant == "academic"
