"""必需组件/专题图例验收条目 —— GOAL-20261129-04 WP1 加性投影的红测。

契约：

- 声明出版导出 + title/north_arrow/scale_bar 缺席 → degraded
  ``export_component_missing``（词表同源 map_critique.C_EXPORT_COMPLETENESS）；
- visible 层带 ``legend_spec`` 而无启用 legend 组件 → blocking
  ``thematic_legend_missing``（legend_spec 是专题分类唯一权威）；
- 组件在位（enabled）时**不产出**条目（disabled 的 legend 也算缺席 ——
  ``enabled is False`` 不计入 present）；
- 未声明出版导出 → 不产出三件套条目（不对抗交互-only 产品）；
- 条目 repairability=proposal_required + suggested=add_component（WP1
  候选映射的输入契约）。
"""
from __future__ import annotations

from app.lib.cartography.acceptance_projection import project_acceptance_report


def _spec(layers=None, components=None, exports=None):
    spec = {"sources": {}, "layers": layers or []}
    if components is not None:
        spec["layout"] = {"components": components}
    if exports is not None:
        spec["exports"] = exports
    return spec


def _project(spec):
    report = project_acceptance_report(
        spec, session_id="sess-1", revision=3,
        fingerprint="carto-sha256:" + "b" * 64)
    return [i.to_dict() for i in report.items
            if i.check == "layout_required_component_present"]


class TestPublicationTrioGate:
    def test_missing_title_reported_when_export_declared(self):
        items = _project(_spec(
            layers=[{"id": "l1", "source": "s1"}],
            components=[{"id": "c-legend", "type": "legend"}],
            exports=[{"fmt": "png"}]))
        by_type = {i["scope"]["component_id"]: i for i in items}
        assert by_type["title"]["status"] == "degraded"
        assert by_type["title"]["reason_code"] == "export_component_missing"
        assert by_type["north_arrow"]["status"] == "degraded"
        assert by_type["scale_bar"]["status"] == "degraded"

    def test_present_components_not_reported(self):
        items = _project(_spec(
            layers=[{"id": "l1", "source": "s1"}],
            components=[
                {"id": "c1", "type": "title"},
                {"id": "c2", "type": "north_arrow"},
                {"id": "c3", "type": "scale_bar"},
                {"id": "c4", "type": "legend"},
            ],
            exports=["png"]))
        assert items == []

    def test_disabled_component_counts_as_missing(self):
        items = _project(_spec(
            layers=[{"id": "l1", "source": "s1"}],
            components=[{"id": "c1", "type": "title", "enabled": False}],
            exports=["png"]))
        by_type = {i["scope"]["component_id"]: i for i in items}
        assert "title" in by_type

    def test_no_export_declaration_no_trio_items(self):
        items = _project(_spec(
            layers=[{"id": "l1", "source": "s1"}],
            components=[{"id": "c1", "type": "legend"}]))
        assert items == []


class TestThematicLegendGate:
    def test_legend_spec_without_legend_component_is_blocking(self):
        layers = [{
            "id": "thematic-1", "source": "s1",
            "legend_spec": {"kind": "graduated", "colors": ["#aaa", "#bbb"]},
        }]
        items = _project(_spec(layers=layers, components=[]))
        legend_items = [i for i in items
                        if i["scope"].get("component_id") == "legend"]
        assert len(legend_items) == 1
        entry = legend_items[0]
        assert entry["status"] == "blocking"
        assert entry["reason_code"] == "thematic_legend_missing"
        assert entry["severity"] == "error"

    def test_enabled_legend_satisfies_gate(self):
        layers = [{
            "id": "thematic-1", "source": "s1",
            "legend_spec": {"kind": "graduated", "colors": ["#aaa", "#bbb"]},
        }]
        items = _project(_spec(
            layers=layers,
            components=[{"id": "c1", "type": "legend"}]))
        assert [i for i in items if i["scope"].get("component_id") == "legend"] == []

    def test_hidden_layer_legend_spec_does_not_require_legend(self):
        layers = [{
            "id": "thematic-1", "source": "s1", "visible": False,
            "legend_spec": {"kind": "graduated", "colors": ["#aaa", "#bbb"]},
        }]
        items = _project(_spec(layers=layers, components=[]))
        assert [i for i in items
                if i["reason_code"] == "thematic_legend_missing"] == []


class TestRepairContract:
    def test_entries_carry_add_component_suggestion(self):
        items = _project(_spec(
            layers=[{"id": "l1", "source": "s1"}],
            components=[{"id": "c1", "type": "legend"}],
            exports=[{"fmt": "pdf"}]))
        assert items, "declared export with only legend must report trio gaps"
        for entry in items:
            assert entry["repairability"] == "proposal_required"
            assert entry["suggested_action"] == "add_component"

    def test_items_are_deterministic_and_bounded(self):
        spec = _spec(layers=[{"id": "l1", "source": "s1"}],
                     components=[], exports=["png"])
        first = _project(spec)
        second = _project(spec)
        assert first == second
        assert len(first) <= 4
