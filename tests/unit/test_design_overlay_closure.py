"""#2570 产品决策 4：设计方案候选浮层自闭合与 agent 关闭通路（A4b）。

- finalize_display 收口成功 → design_candidates 面板从 layout 摘除，
  收据 design_overlay_closure.closed=True（幂等：无面板 = closed False）；
- webgis_map_design_select action="dismiss" → 同一摘除缝（agent 关闭
  通路），重复 dismiss typed 报 overlay_absent 不谎报成功。
"""
import uuid

import pytest

from app.services.mapspec.lifecycle_engine import (
    MapSpecLifecycleEngine,
    UpsertLayerIntent,
)
from app.services.mapspec.store import mapspec_store_instance

pytestmark = pytest.mark.cartography


async def _seed_layer_with_overlay(session_id: str) -> int:
    """一个数据层 + design_candidates 浮层面板；返回 revision。"""
    engine = MapSpecLifecycleEngine()
    res = await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={
                "id": "poi-main",
                "type": "circle",
                "source": "src-poi-main",
                "paint": {"circle-color": "#ff0000"},
            },
            source_data={
                "type": "geojson",
                "inlineData": {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point",
                                         "coordinates": [104.0, 30.6]},
                            "properties": {"name": "p1", "score": 1.0},
                        }
                    ],
                },
            },
        ),
    )
    assert not res.is_error
    from app.services.mapspec_store import mapspec_store

    comp_res = await mapspec_store.layout_set(
        session_id,
        components=[{
            "id": "design-candidates", "type": "design_candidates",
            "position": "top-left", "priority": 49,
            "options": {"design": {"count": 2,
                                   "selected": "visual_heatmap",
                                   "candidates": []}},
        }],
        origin="agent", actor="test",
    )
    assert comp_res.get("success") is True, comp_res
    return res.mutation_revision


def _layout_types(spec: dict) -> list[str]:
    return [
        str(c.get("type")) for c in
        (spec.get("layout") or {}).get("components") or []
    ]


@pytest.mark.asyncio
async def test_finalize_display_closes_design_overlay():
    from app.tools.layer_manager import register_layer_management_tools
    from app.tools.registry import ToolRegistry

    sid = f"overlay-close-{uuid.uuid4().hex[:8]}"
    await _seed_layer_with_overlay(sid)

    registry = ToolRegistry()
    register_layer_management_tools(registry)
    result = await registry.dispatch(
        "finalize_display", {"show_refs": ["poi-main"]}, session_id=sid,
    )
    payload = result.result if hasattr(result, "result") else result
    if hasattr(payload, "llm_payload"):
        payload = payload.llm_payload
    assert payload.get("success") is True, payload
    closure = payload.get("design_overlay_closure") or {}
    assert closure.get("closed") is True, closure
    spec = await mapspec_store_instance.get_mapspec(sid) or {}
    assert "design_candidates" not in _layout_types(spec)

    # 幂等：再次收口（无面板）→ closed False / overlay_absent，不谎报
    result2 = await registry.dispatch(
        "finalize_display", {"show_refs": ["poi-main"]}, session_id=sid,
    )
    payload2 = result2.result if hasattr(result2, "result") else result2
    if hasattr(payload2, "llm_payload"):
        payload2 = payload2.llm_payload
    assert payload2.get("success") is True
    closure2 = payload2.get("design_overlay_closure") or {}
    assert closure2.get("closed") is False
    assert closure2.get("reason") == "overlay_absent"


@pytest.mark.asyncio
async def test_design_select_dismiss_closes_overlay():
    from app.services.gis_harness.tools import register_gis_harness_tools
    from app.tools.registry import ToolRegistry

    sid = f"overlay-dismiss-{uuid.uuid4().hex[:8]}"
    await _seed_layer_with_overlay(sid)

    registry = ToolRegistry()
    register_gis_harness_tools(registry)
    res = await registry.dispatch(
        "webgis_map_design_select",
        {"query": "关闭设计候选", "session_id": sid, "action": "dismiss",
         "reason": "agent 关闭通路验证"},
        session_id=sid,
    )
    payload = res.result if hasattr(res, "result") else res
    if hasattr(payload, "llm_payload"):
        payload = payload.llm_payload
    assert payload.get("success") is True, payload
    assert payload.get("action") == "dismiss"
    assert payload.get("closed") is True

    spec = await mapspec_store_instance.get_mapspec(sid) or {}
    assert "design_candidates" not in _layout_types(spec)

    # 重复 dismiss：typed overlay_absent，不谎报成功
    res2 = await registry.dispatch(
        "webgis_map_design_select",
        {"query": "再次关闭", "session_id": sid, "action": "dismiss"},
        session_id=sid,
    )
    payload2 = res2.result if hasattr(res2, "result") else res2
    if hasattr(payload2, "llm_payload"):
        payload2 = payload2.llm_payload
    assert payload2.get("success") is False
    assert payload2.get("reason") == "overlay_absent"
