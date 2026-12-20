"""GIS Harness agent 工具契约测试：webgis_map_intent / webgis_map_product /
webgis_component_update。"""
import pytest
import shutil

from app.services.session_data import session_data_manager
from app.services.mapspec.store import BASE_STORAGE_DIR
from app.tools.registry import ToolRegistry
from app.services.gis_harness.tools import register_gis_harness_tools


@pytest.fixture
def registry():
    reg = ToolRegistry()
    register_gis_harness_tools(reg)
    return reg


@pytest.fixture
async def clean_session():
    sid = "test-gis-harness-tools-session"
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)
    yield sid
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


def _point_fc(n: int) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0 + i * 0.01, 30.6]},
         "properties": {"name": f"p{i}"}}
        for i in range(n)
    ]}


@pytest.mark.asyncio
async def test_map_intent_tool_deterministic(registry):
    res = await registry.dispatch(
        "webgis_map_intent", {"query": "成都小学的分布情况"}, session_id=None,
    )
    assert res["success"] is True
    assert res["intent"]["task"] == "distribution_overview"
    assert res["recommended_recipe"] == "poi_distribution_overview"
    assert res["plan"]["status"] == "draft"
    caps = {c["capability"] for c in res["capabilities"]}
    assert "poi_query" in caps
    # 无副作用：不写 MapSpec、不查数据


@pytest.mark.asyncio
async def test_map_intent_tool_merges_hints_explicitly(registry):
    res = await registry.dispatch(
        "webgis_map_intent",
        {"query": "成都每平方公里小学密度",
         "task_hint": "distribution_overview"},  # 试图降级 → 被护栏拒绝
        session_id=None,
    )
    assert res["intent"]["task"] == "analytical_density"
    assert any("rejected" in h for h in res["intent"]["hint_applied"])


@pytest.mark.asyncio
async def test_map_intent_discloses_explicit_export_delivery(registry):
    """显式「导出…为图片」：交付契约随意图结果 upfront 披露（Case 5 r6 实测
    export_intents 为空 → 计划无导出交付物，收尾丢步骤时导出从未发生）。"""
    res = await registry.dispatch(
        "webgis_map_intent",
        {"query": "生成成都市小学专题分布图，然后导出当前地图为图片"},
        session_id=None,
    )
    assert res["intent"]["export_intents"] == ["png"]
    assert res["deliverables"]["tool"] == "export_thematic_map"
    assert res["deliverables"]["formats"] == ["png"]
    assert "导出交付: png" in res["summary"]
    # 计划交付物并集（模板缺省导出 ∪ 意图显式格式）
    assert "png" in res["plan"]["exports"]

    plain = await registry.dispatch(
        "webgis_map_intent", {"query": "成都小学的分布情况"}, session_id=None)
    assert "deliverables" not in plain and "导出交付" not in plain["summary"]


@pytest.mark.asyncio
async def test_map_product_golden_flow(registry, clean_session):
    """Golden：充足点数 POI ref → 热力+点授权 + 组件 + evidence。"""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref, "title": "成都市小学分布"},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert res["recipe_id"] == "poi_distribution_overview"
    # 热力 + 点两层都授权
    cartos = {b["cartography"] for b in res["layers"]}
    assert "visual_heatmap" in cartos and "point_overlay" in cartos
    # 组件落 MapSpec
    comp_types = [c["type"] for c in res["components"]]
    assert "title" in comp_types and "continuous_colorbar" in comp_types
    from app.services.mapspec_store import mapspec_store
    spec = await mapspec_store.get_mapspec(clean_session)
    assert any(c["type"] == "title" and c["options"]["text"] == "成都市小学分布"
               for c in spec["layout"]["components"])
    assert any(ly["type"] == "heatmap" for ly in spec["layers"])
    # 产品证据完整
    ev = res["map_product_evidence"]
    assert ev["intent_resolution"]["task"] == "distribution_overview"
    assert ev["recipe_selection"]["selected"] == "poi_distribution_overview"
    # #784: 教育模板规划的 reference 行政区层未绑定（本流程只授权热力+点）
    # —— completeness 必须如实列出缺失的规划层，不再假报 complete。
    comp = ev["map_product_completeness"]
    assert comp["complete"] is False
    assert "planned_layers" in comp["missing"]
    assert comp["unbound_planned_layers"] == ["administrative_choropleth"]
    assert comp["present"]["interactive_map"] is True


@pytest.mark.asyncio
async def test_map_product_buffer_task_does_not_author_density_heatmap(registry, clean_session):
    """视觉闭环 QA Case 4：「两级服务覆盖缓冲区」+ task_hint=buffer 曾落到
    poi_distribution_overview，产品层给缓冲叠加图强行补一张热力图和 0–1 色条。
    缓冲任务的成品是缓冲面 + 点叠加：不授权热力，图例是分类图例。"""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "以中心城区小学点位为中心，生成 500 米和 1000 米两级服务覆盖缓冲区，"
                  "叠加原始学校点位，用半透明色区分两级覆盖区",
         "session_id": clean_session, "primary_ref": ref, "task_hint": "buffer"},
        session_id=clean_session,
    )
    assert res["success"] is True, res.get("message")
    assert res["recipe_id"] == "proximity_analysis"
    assert "visual_heatmap" not in {b["cartography"] for b in res["layers"]}
    from app.services.mapspec_store import mapspec_store
    spec = await mapspec_store.get_mapspec(clean_session)
    assert not any(ly["type"] == "heatmap" for ly in spec["layers"])


@pytest.mark.asyncio
async def test_map_product_7_points_fallback_evidence(registry, clean_session):
    """Case B 工具级：7 点 → 热力禁用 + fallback 证据 + 点图补齐。"""
    ref = await session_data_manager.store(clean_session, _point_fc(7), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    cartos = {b["cartography"] for b in res["layers"]}
    assert "visual_heatmap" not in cartos  # 热力被确定性禁用
    assert "point_overlay" in cartos
    fb = res["fallbacks"][0]
    assert fb["reason_code"] == "INSUFFICIENT_POINTS"
    assert fb["evidence"] == {"point_count": 7, "min_points": 10}
    from app.services.mapspec_store import mapspec_store
    spec = await mapspec_store.get_mapspec(clean_session)
    assert not any(ly["type"] == "heatmap" for ly in spec["layers"])


@pytest.mark.asyncio
async def test_map_product_binds_existing_layers(registry, clean_session):
    """已有 dispatch 授权的图层（layer_ids）被角色绑定，不重复授权。"""
    from app.services.analysis_cartography_converter import (
        convert_analysis_to_mapspec_layer,
    )
    from app.services.mapspec_store import mapspec_store
    fc = _point_fc(30)
    layer, _, _ = convert_analysis_to_mapspec_layer({
        "geojson": fc, "algorithm": "heatmap_data", "type_hint": "heatmap",
        "metadata": {"radius_px": 18, "point_count": 30},
    })
    layer["id"] = "result-existing"
    await mapspec_store.layer_upsert(clean_session, layer, fc)

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "layer_ids": ["result-existing"]},
        session_id=clean_session,
    )
    assert res["success"] is True
    binding = next(b for b in res["layers"] if b["layer_id"] == "result-existing")
    assert binding["role"] == "primary" and binding["cartography"] == "visual_heatmap"
    # 只补点叠加（不重复建热力层）
    authored = [b for b in res["layers"] if b.get("authored")]
    assert all(b["cartography"] == "point_overlay" for b in authored)


@pytest.mark.asyncio
async def test_component_update_mutation_only(registry, clean_session):
    """『换一个指南针』：只改组件，图层不动。"""
    from app.services.gis_harness.components import build_default_components
    from app.services.mapspec_store import mapspec_store
    fc = _point_fc(20)
    from app.services.analysis_cartography_converter import (
        convert_analysis_to_mapspec_layer,
    )
    layer, _, _ = convert_analysis_to_mapspec_layer({"geojson": fc, "algorithm": "heatmap_data",
                                                     "type_hint": "heatmap",
                                                     "metadata": {"point_count": 20}})
    layer["id"] = "result-heat"
    await mapspec_store.layer_upsert(clean_session, layer, fc)
    comps = build_default_components(primary_cartography="visual_heatmap")
    await mapspec_store.layout_set(clean_session, components=[c.to_mapspec() for c in comps])

    res = await registry.dispatch(
        "webgis_component_update",
        {"session_id": clean_session, "component_type": "north_arrow",
         "options": {"variant": "compass_rose"}},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert res["change"]["options"]["to"]["variant"] == "compass_rose"
    ev = res["component_mutation_evidence"]
    assert ev["layer_count_unchanged"] is True
    assert ev["layers_before"] == ev["layers_after"]
    spec = await mapspec_store.get_mapspec(clean_session)
    north = next(c for c in spec["layout"]["components"] if c["type"] == "north_arrow")
    assert north["options"]["variant"] == "compass_rose"


@pytest.mark.asyncio
async def test_component_update_requires_target(registry, clean_session):
    res = await registry.dispatch(
        "webgis_component_update",
        {"session_id": clean_session, "component_type": "north_arrow"},
        session_id=clean_session,
    )
    assert res["success"] is False
    assert "至少提供一个突变字段" in res["message"]


@pytest.mark.asyncio
async def test_map_intent_registered_in_full_registry():
    """经 init_tools 全量注册后三个工具在册（Pi webgis_execute 代理可达）。"""
    from app.tools import init_tools
    reg = ToolRegistry()
    init_tools(reg)
    for name in ("webgis_map_intent", "webgis_map_product", "webgis_component_update"):
        assert name in reg._tools


def _polygon_fc(n: int = 8) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "Polygon", "coordinates": [[[104.0 + i * 0.01, 30.6],
                                                          [104.01 + i * 0.01, 30.6],
                                                          [104.01 + i * 0.01, 30.61],
                                                          [104.0 + i * 0.01, 30.61],
                                                          [104.0 + i * 0.01, 30.6]]]},
         "properties": {"name": f"zone{i}"}}
        for i in range(n)
    ]}


@pytest.mark.asyncio
async def test_map_product_polygon_case_c(registry, clean_session):
    """Case C 工具级：Polygon 主数据 → 热力禁用 + GEOMETRY_NOT_SUPPORTED 证据。"""
    ref = await session_data_manager.store(clean_session, _polygon_fc(), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    cartos = {b["cartography"] for b in res["layers"]}
    assert "visual_heatmap" not in cartos
    reasons = {f["reason_code"] for f in res["fallbacks"]}
    assert "GEOMETRY_NOT_SUPPORTED" in reasons
    from app.services.mapspec_store import mapspec_store
    spec = await mapspec_store.get_mapspec(clean_session)
    assert not any(ly["type"] == "heatmap" for ly in spec["layers"])


@pytest.mark.asyncio
async def test_map_product_recipe_id_plan_continuity(registry, clean_session):
    """计划连续性：意图阶段接受的 recipe_id 纠偏在产品阶段保留。"""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref, "recipe_id": "point_density"},
        session_id=clean_session,
    )
    assert res["recipe_id"] == "point_density"
    assert res["plan_id"].startswith("plan-")


@pytest.mark.asyncio
async def test_primary_ref_not_transparently_dereferenced(registry, clean_session):
    """skip-list 直接断言：工具收到的是 ref 游标字符串，而非内联 FC。"""
    from unittest.mock import AsyncMock, patch

    ref = await session_data_manager.store(clean_session, _point_fc(15), prefix="geojson")
    calls = []
    original = session_data_manager.get_ref_descriptor

    async def spy(sid, rid):
        calls.append(rid)
        return await original(sid, rid)

    with patch.object(session_data_manager, "get_ref_descriptor", AsyncMock(side_effect=spy)):
        res = await registry.dispatch(
            "webgis_map_product",
            {"query": "成都小学的分布情况", "session_id": clean_session,
             "primary_ref": ref},
            session_id=clean_session,
        )
    # 工具按原始 ref 字符串取 descriptor —— 透明解引用没有发生（否则收到
    # 的是 dict，get_ref_descriptor 收不到 ref 串，流程也不会有热力层）。
    assert ref in calls
    assert res["success"] is True


@pytest.mark.asyncio
async def test_map_product_through_dispatch_service(registry, clean_session):
    """经 ToolDispatchService 全链路：raw_result 携带产品证据 + slim payload。"""
    from app.services.tool_dispatch_service import ToolDispatchService

    ref = await session_data_manager.store(clean_session, _point_fc(40), prefix="geojson")
    service = ToolDispatchService(registry=registry)
    executed: set = set()
    result = await service.dispatch(
        {"id": "call_prod_1",
         "function": {"name": "webgis_map_product",
                      "arguments": {"query": "成都小学的分布情况",
                                    "session_id": clean_session,
                                    "primary_ref": ref}}},
        clean_session, executed,
    )
    assert result.status == "ok"
    raw = result.raw_result
    assert isinstance(raw.get("map_product_evidence"), dict)
    assert raw["map_product_evidence"]["recipe_selection"]["selected"] == \
        "poi_distribution_overview"
    # slim 事件与 LLM payload 不携带全量 FC（fetch-on-demand 不变量）
    assert "FeatureCollection" not in result.llm_payload or \
        result.llm_payload.count("coordinates") < 5
    # dedup：同 turn 内完全相同的调用被拦截为 repeated
    result2 = await service.dispatch(
        {"id": "call_prod_1",
         "function": {"name": "webgis_map_product",
                      "arguments": {"query": "成都小学的分布情况",
                                    "session_id": clean_session,
                                    "primary_ref": ref}}},
        clean_session, executed,
    )
    assert result2.status == "repeated"


@pytest.mark.asyncio
async def test_map_product_heatmap_carries_legend_and_colorbar_binding(registry, clean_session):
    """#718: product-authored heatmap layers carry legend_spec from the same
    NATIVE_HEATMAP_COLORS source as heatmap_data, and the colorbar component
    references the authored layer + palette."""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref, "palette": "viridis"},
        session_id=clean_session,
    )
    assert res["success"] is True
    from app.services.mapspec_store import mapspec_store
    spec = await mapspec_store.get_mapspec(clean_session)
    heat = next(ly for ly in spec["layers"] if ly["type"] == "heatmap")
    ls = heat.get("legend_spec")
    assert isinstance(ls, dict) and ls["type"] == "continuous", (
        f"product-authored heatmap must carry legend_spec, got {ls}"
    )
    from app.lib.cartography.palettes import heatmap_legend_colors
    assert ls["palette_colors"] == heatmap_legend_colors("viridis")
    bar = next(
        c for c in spec["layout"]["components"] if c["type"] == "continuous_colorbar"
    )
    assert bar["options"].get("layerId") == heat["id"], (
        f"colorbar must bind the authored heatmap layer, got {bar['options']}"
    )
    assert bar["options"].get("palette") == "viridis"


@pytest.mark.asyncio
async def test_map_product_evidence_candidates_not_degenerate(registry, clean_session):
    """#723: recipe_selection.candidates must record the selector's actual
    candidate set, not a post-hoc [selected_id] singleton."""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session, "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    candidates = res["map_product_evidence"]["recipe_selection"]["candidates"]
    assert res["recipe_id"] in candidates
    assert len(candidates) >= 1
    # the list must come from select_candidates (recipe ids incl. unselected),
    # not from filtering all_ids by the selection
    if len(candidates) == 1:
        from app.services.gis_harness.intent import resolve_map_request_intent
        from app.services.gis_harness.planner import MapProductPlanner
        planner = MapProductPlanner()
        expected = [
            c.id for c in planner.recipes.select_candidates(
                resolve_map_request_intent("成都小学的分布情况"))
        ]
        assert candidates == expected


@pytest.mark.asyncio
async def test_map_product_authoring_failure_flagged_not_swallowed(registry, clean_session, monkeypatch):
    """#716: when authoring commits fail, the tool must say so — flag +
    warnings + honest summary — instead of reporting a clean product."""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")

    from app.services.mapspec_store import mapspec_store as _store

    async def _fail_upsert(session_id, layer, source_data=None):
        return {"success": False, "message": "injected failure 716"}

    monkeypatch.setattr(_store, "layer_upsert", _fail_upsert)

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    # nothing mounted → the caller must not treat this as a complete product
    assert res.get("cartographic_authoring_failed") is True
    assert res["layers"] == []
    assert any("authoring failed" in w for w in res.get("warnings", []))
    assert "⚠" in res["summary"]


@pytest.mark.asyncio
async def test_map_product_warnings_survive_evidence_forward(registry, clean_session, monkeypatch):
    """review P2-8：早前入账的 warnings 不得被后续 evidence forward 抹掉。

    layer_upsert（heatmap/points 授权）与 layout_set 各自的降级披露都必须在
    终稿 warnings 里在场 —— 整体替换会让产品门/scope/legend/converter 等先前
    披露静默丢失。
    """
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")

    from app.services.mapspec_store import mapspec_store as _store

    async def _warn_upsert(session_id, layer, source_data=None):
        return {"success": True, "warnings": ["injected upsert degradation"]}

    real_layout_set = _store.layout_set

    async def _warn_layout_set(session_id, *a, **k):
        res = await real_layout_set(session_id, *a, **k)
        if isinstance(res, dict):
            res["warnings"] = ["injected layout degradation"]
        return res

    monkeypatch.setattr(_store, "layer_upsert", _warn_upsert)
    monkeypatch.setattr(_store, "layout_set", _warn_layout_set)

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref, "title": "成都市小学分布"},
        session_id=clean_session,
    )
    warnings = res.get("warnings") or []
    assert any("injected upsert degradation" in w for w in warnings), (
        f"layer_upsert 披露被后续 forward 抹掉：{warnings}"
    )
    assert any("injected layout degradation" in w for w in warnings), (
        f"layout_set 披露缺席：{warnings}"
    )


@pytest.mark.asyncio
async def test_completeness_interactive_map_requires_bound_layer(registry, clean_session):
    """#716: interactive_map completeness counts AUTHORED+BOUND layers, not
    planned-defaulted ones."""
    from app.services.gis_harness.planner import MapProductPlanner
    from app.services.gis_harness.intent import resolve_map_request_intent

    planner = MapProductPlanner()
    plan = planner.plan_from_intent(
        resolve_map_request_intent("成都小学的分布情况"),
    )
    plan = planner.finalize_with_profile(plan, {"featureCount": 60, "geometryTypes": ["Point"]})
    # planned layers exist and default enabled, but nothing is bound yet
    assert any(ly.enabled for ly in plan.map_layers)
    comp = planner.assess_completeness(plan)
    assert comp["present"]["interactive_map"] is False, (
        "planned-but-unbound layers must not count as interactive_map present"
    )


# ─── #784: 角色绑定 / 缺层可见性 / done 能力面 契约 ────────────────────────


@pytest.mark.asyncio
async def test_map_product_simple_view_complete_and_primary(registry, clean_session):
    """#784: simple_view 流（primary_ref 点数据）→ 单层绑定 primary 角色，
    completeness 真实 complete。旧实现把 circle 一律记成
    secondary/point_overlay，计划标签 simple_point_map 永远匹配不上，
    已挂载图层的产品被误报 incomplete。"""
    ref = await session_data_manager.store(clean_session, _point_fc(12), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "给我看看成都小学", "session_id": clean_session, "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert res["layers"], "点主数据应授权一个点图层"
    first = res["layers"][0]
    assert first["role"] == "primary"
    assert first["cartography"] == "simple_point_map"
    assert first["layer_type"] == "circle"  # 实际图层类型如实记录
    comp = res["completeness"]
    assert comp["missing"] == []
    assert comp["complete"] is True


@pytest.mark.asyncio
async def test_map_product_grid_flow_binds_aggregate_grid(registry, clean_session):
    """#784: 格网流绑定 H3 fill → 计划标签 aggregate_grid + primary 角色
    （旧实现记成 reference/administrative_choropleth）；h3_binning
    provenance 使 grid_binning 步骤标记完成。"""
    from app.services.analysis_cartography_converter import (
        convert_analysis_to_mapspec_layer,
    )
    from app.services.mapspec_store import mapspec_store
    h3_layer, _, _ = convert_analysis_to_mapspec_layer({
        "geojson": _polygon_fc(25), "algorithm": "h3_binning",
    })
    h3_layer["id"] = "result-h3"
    await mapspec_store.layer_upsert(clean_session, h3_layer, _polygon_fc(25))
    # 主数据是原始点（格网聚合的输入）—— eligibility 以输入点数判定
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学按格网分布", "session_id": clean_session,
         "layer_ids": ["result-h3"], "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    binding = next(b for b in res["layers"] if b["layer_id"] == "result-h3")
    assert binding["role"] == "primary"
    assert binding["cartography"] == "aggregate_grid"
    assert binding["layer_type"] == "fill"
    comp = res["completeness"]
    assert comp["present"]["statistics"] is True
    assert comp["complete"] is True


@pytest.mark.asyncio
async def test_map_product_admin_flow_choropleth_binds_primary(registry, clean_session):
    """#784: 行政统计流绑定 spatial_aggregate 的 fill → primary 角色（旧实现
    一律 reference）；admin_aggregation 步骤经 provenance 映射标记完成，
    statistics 维不再误报 missing。"""
    from app.services.analysis_cartography_converter import (
        convert_analysis_to_mapspec_layer,
    )
    from app.services.mapspec_store import mapspec_store
    agg_layer, _, _ = convert_analysis_to_mapspec_layer({
        "geojson": _polygon_fc(5), "algorithm": "spatial_aggregate",
    })
    agg_layer["id"] = "result-aggregate"
    await mapspec_store.layer_upsert(clean_session, agg_layer, _polygon_fc(5))

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "统计各区小学数量并绘图", "session_id": clean_session,
         "layer_ids": ["result-aggregate"]},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert res["recipe_id"] == "administrative_choropleth"
    binding = next(b for b in res["layers"] if b["layer_id"] == "result-aggregate")
    assert binding["role"] == "primary", "choropleth 主层不得降级为 reference"
    assert binding["cartography"] == "administrative_choropleth"
    assert binding["layer_type"] == "fill"
    comp = res["completeness"]
    assert comp["present"]["statistics"] is True
    assert comp["complete"] is True


@pytest.mark.asyncio
async def test_map_product_polygon_primary_ref_no_duplicate_fill(registry, clean_session):
    """#784: 面 primary_ref 不再授权 product-*-points 常量 fill 重复层
    （need_points 必须以真实点几何为前提）。"""
    from app.services.mapspec_store import mapspec_store
    ref = await session_data_manager.store(clean_session, _polygon_fc(), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session, "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    spec = await mapspec_store.get_mapspec(clean_session)
    assert not any(
        ly["id"].endswith("-points") or ly.get("type") == "circle"
        for ly in spec["layers"]
    ), "面主数据上不得授权点叠加/重复 fill 层"


# ─── #781: 栅格 primary_ref 不落 POI 产品族 ───────────────────────────────


def _raster_payload() -> dict:
    return {"file_path": "/tmp/ndvi_test.tif", "bounds": [104.0, 30.6, 104.1, 30.7],
            "width": 8, "height": 8, "band": 1}


@pytest.mark.asyncio
async def test_map_product_raster_query_routes_raster_recipe(registry, clean_session):
    """#781: 栅格查询（intent 阶段）→ raster_distribution recipe，产品阶段
    不再对栅格 ref 授权挂在 geojson 名义源上的空 circle 层。"""
    from app.services.mapspec_store import mapspec_store
    ref = await session_data_manager.store(clean_session, _raster_payload(), prefix="raster")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "分析某栅格NDVI并生成专题图", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert res["recipe_id"] == "raster_distribution"
    assert res["layers"] == [], "栅格主数据不得经 POI 授权路径产出 circle 层"
    spec = await mapspec_store.get_mapspec(clean_session)
    for ly in spec["layers"]:
        source = spec.get("sources", {}).get(ly.get("source", ""), {})
        if ly.get("type") == "circle":
            assert source.get("type") != "geojson" or source.get("ref_id") != ref, (
                "不得提交 geojson 名义源指向栅格 artifact 的 circle 层"
            )


@pytest.mark.asyncio
async def test_map_product_raster_descriptor_gates_point_authoring(registry, clean_session):
    """#781: 即便查询是 POI 措辞，descriptor 判定 raster 的 primary_ref
    也不触发点层授权（gate 不依赖 intent 词汇命中）。"""
    ref = await session_data_manager.store(clean_session, _raster_payload(), prefix="raster")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session, "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    assert all(not b["layer_id"].endswith("-points") for b in res["layers"])
    assert all(b.get("layer_type") != "circle" for b in res["layers"])


# ─── #780 / #785: intent 工具面的 hint 语义 ──────────────────────────────


@pytest.mark.asyncio
async def test_map_intent_invalid_task_hint_degrades_gracefully(registry):
    """#780: 单个非法 task hint 值不再让整个 intent 工具调用失败。"""
    res = await registry.dispatch(
        "webgis_map_intent",
        {"query": "成都小学的分布情况", "task_hint": "accessibility"},
        session_id=None,
    )
    assert res["success"] is True
    assert res["intent"]["task"] == "distribution_overview"
    assert any("rejected (invalid value)" in h for h in res["intent"]["hint_applied"])


@pytest.mark.asyncio
async def test_map_intent_subject_hint_typed_by_token_tables(registry):
    """#785: 主体提示经栅格/面/线 token 表定类型 —— NDVI 是 raster 主体，
    不再无条件 poi（geometry_expectation 同步重算）。"""
    res = await registry.dispatch(
        "webgis_map_intent",
        {"query": "分析这个数据并制图", "subject_hint": "NDVI"},
        session_id=None,
    )
    intent = res["intent"]
    assert intent["subject"]["type"] == "raster"
    assert intent["subject"]["category"] == "ndvi"
    assert intent["entity_type"] == "raster"
    assert intent["geometry_expectation"] == "raster"


@pytest.fixture
def full_registry():
    """完整工具注册表（capability → tool 裁决需要真实分析工具在场）。"""
    from app.tools import init_tools

    reg = ToolRegistry()
    init_tools(reg)
    return reg


@pytest.mark.asyncio
async def test_map_product_evidence_carries_registry_orchestration(full_registry, clean_session):
    """§27: map_product_evidence 携带 capability/algorithm/map_model/template
    裁决证据 + artifact lineage（有界）。"""
    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await full_registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    ev = res["map_product_evidence"]
    # capability_resolution：与 plan 的 DataRequirement 同源
    caps = {c["capability"]: c for c in ev["capability_resolution"]}
    assert caps["poi_query"]["resolved_tool"] == "query_local_poi"
    assert caps["poi_query"]["resolved_algorithm"] == "poi.query.local"
    # algorithm_selection：裁决理由 + fallback trail 结构
    algos = {a["capability"]: a for a in ev["algorithm_selection"]}
    assert algos["poi_query"]["status"] == "resolved"
    assert algos["poi_query"]["algorithm"] == "poi.query.local"
    assert algos["poi_query"]["reason"]
    # map_model_selection：图层 → 模型解析（模型库权威）
    models = {m["cartography"]: m for m in ev["map_model_selection"]}
    assert models["visual_heatmap"]["map_model"] == "visual_heatmap"
    assert models["visual_heatmap"]["layer_type"] == "heatmap"
    assert models["visual_heatmap"]["source"] == "map_model_registry"
    # template_selection：确定性选择器证据
    assert ev["template_selection"]["template_id"] == "education_facility_distribution"
    assert ev["template_selection"]["decision"]["reason"]
    # artifact_lineage：绑定图层 → 语义 artifact 类型
    lineage = ev["artifact_lineage"]
    assert lineage, "artifact lineage evidence missing"
    heat = next((e for e in lineage if e["cartography"] == "visual_heatmap"), None)
    assert heat is not None
    # 热力层直接消费 POI 点集（source_capability=poi_query），经渲染态密度
    # 表达 —— lineage 如实记录数据源 artifact，不虚构中间密度产物。
    assert heat["capability"] == "poi_query"
    assert heat["artifact_type"] == "poi_feature_set"
    assert heat["source_ref"] == ref


@pytest.mark.asyncio
async def test_map_intent_reports_resolved_algorithm(full_registry):
    res = await full_registry.dispatch(
        "webgis_map_intent", {"query": "成都小学六边形网格统计"}, session_id=None,
    )
    caps = {c["capability"]: c for c in res["capabilities"]}
    assert caps["grid_binning"]["resolved_tool"] == "h3_binning"
    assert caps["grid_binning"]["resolved_algorithm"] == "spatial.grid.h3"


@pytest.mark.asyncio
async def test_map_product_evidence_fallback_decisions_matches_fallbacks(registry, clean_session):
    """#1067(E-2): fallback_decisions 此前恒 []（位于 out.update 字面量内部，
    求值时 out 尚无 fallbacks 键）—— spec §2.7 要求证据携带回退转录。"""
    ref = await session_data_manager.store(clean_session, _point_fc(7), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    ev = res["map_product_evidence"]
    assert res["fallbacks"], "前置条件：7 点场景应有 fallback"
    assert ev["fallback_decisions"] == res["fallbacks"]


@pytest.mark.asyncio
async def test_map_product_raster_primary_does_not_mark_point_caps(registry, clean_session):
    """#1067: done_caps 此前无差别标 {poi_query, point_profile, raster_source}
    —— 栅格/面主数据把点类能力也标完成（completeness 谎报）。"""
    # 用面要素主数据（无 Point 几何）触发非点分支
    poly_fc = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [
                [[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7], [104.0, 30.6]]]},
            "properties": {"name": "区"},
        }],
    }
    ref = await session_data_manager.store(clean_session, poly_fc, prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都各区人口分布专题图", "session_id": clean_session,
         "primary_ref": ref},
        session_id=clean_session,
    )
    assert res["success"] is True
    caps = {c["capability"]: c for c in res["map_product_evidence"]["capability_resolution"]}
    # 面主数据：点档案能力不应被标记为 available
    if "point_profile" in caps:
        assert caps["point_profile"]["status"] != "available", \
            "面主数据不得把 point_profile 标记为完成"


def test_candidate_why_handles_blank_condition_reason():
    """condition 首句为空且 reasons 为空时不得 IndexError。"""
    from types import SimpleNamespace

    from app.services.gis_harness.tool_map_product import _candidate_why

    blank = SimpleNamespace(condition_reasons_zh=[""], reasons_zh=[])
    assert _candidate_why(blank) == ""
    fallback = SimpleNamespace(condition_reasons_zh=[], reasons_zh=["core reason"])
    assert _candidate_why(fallback) == "core reason"


def _line_fc(n: int = 3) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "LineString", "coordinates": [[104.0 + i * 0.01, 30.6], [104.05, 30.65]]},
         "properties": {"weight": 10 + i}}
        for i in range(n)
    ]}


@pytest.mark.asyncio
async def test_map_product_binds_flow_role_to_layer_declaring_flow(registry, clean_session):
    """视觉闭环 QA Case 9：同类型的边界线与流向边层一起进产品时，流向主角色
    此前按出现顺序给了边界线，图例描述的是边界。带 flow 声明的层优先对号。"""
    from app.services.mapspec.lifecycle_engine import (
        InitProjectIntent,
        MapSpecLifecycleEngine,
        UpsertLayerIntent,
    )

    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(clean_session, InitProjectIntent())
    for layer_id, extra in (
        ("boundary-line", {}),
        ("flow-fam-edges", {"flow": {"schema_version": "od_flow.v1"}, "type": "line"}),
    ):
        await engine.apply_mutation(
            clean_session,
            UpsertLayerIntent(
                layer={"id": layer_id, "source": f"s-{layer_id}", "type": "line",
                       "paint": {"line-color": "#123456"}, **extra},
                source_data=_line_fc(),
            ),
        )
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "绘制跨区域通勤流向图：用弧线连接起点与终点，线宽映射流向强度",
         "session_id": clean_session,
         "layer_ids": ["boundary-line", "flow-fam-edges"],
         "task_hint": "mobility_flow"},
        session_id=clean_session,
    )
    assert res["success"] is True, res.get("message")
    roles = {b["layer_id"]: (b["role"], b["cartography"]) for b in res["layers"]}
    assert roles["flow-fam-edges"] == ("primary", "flow_od_arc")
    assert roles["boundary-line"][1] != "flow_od_arc"


@pytest.mark.asyncio
async def test_map_product_multi_variable_product_uses_composite_legend(registry, clean_session):
    """视觉闭环 QA Case 10：分级设色面 + 分级圆点两套自带 legend_spec 的专题层
    进同一产品时，图例应是 composite（两套都展示），而不是只显示主层那一套。"""
    from app.services.mapspec.lifecycle_engine import (
        InitProjectIntent,
        MapSpecLifecycleEngine,
        UpsertLayerIntent,
    )
    from app.services.mapspec_store import mapspec_store

    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(clean_session, InitProjectIntent())
    polygon_fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [
            [[104.0 + i * 0.1, 30.6], [104.08 + i * 0.1, 30.6], [104.08 + i * 0.1, 30.68], [104.0 + i * 0.1, 30.6]]]},
         "properties": {"ratio": 10 + i, "supply": 3 + i}} for i in range(3)
    ]}
    for layer_id, layer_type, field in (
        ("result-ratio-fill", "fill", "ratio"),
        ("result-supply-points", "circle", "supply"),
    ):
        await engine.apply_mutation(
            clean_session,
            UpsertLayerIntent(
                layer={"id": layer_id, "source": f"s-{layer_id}", "type": layer_type,
                       "paint": {"fill-color": "#fed976"} if layer_type == "fill" else {"circle-color": "#4292c6"},
                       "legend_spec": {"type": "graduated", "field": field, "title": field,
                                       "breaks": [11, 12], "labels": ["10 - 11", "11 - 12"],
                                       "palette_colors": ["#fed976", "#fd8d3c"]}},
                source_data=polygon_fc,
            ),
        )
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "在一张图上同时展示各区需求规模与供给数量，并突出优先补建区域",
         "session_id": clean_session,
         "layer_ids": ["result-ratio-fill", "result-supply-points"],
         "task_hint": "spatial_equity"},
        session_id=clean_session,
    )
    assert res["success"] is True, res.get("message")
    spec = await mapspec_store.get_mapspec(clean_session)
    legends = [c for c in (spec.get("layout", {}).get("components") or [])
               if c.get("type") == "legend"]
    assert legends, "产品应带图例组件"
    assert legends[0].get("variant") == "composite"


@pytest.mark.asyncio
async def test_map_product_next_action_closes_display_on_bound_layers(registry, clean_session):
    """视觉闭环 QA Case 10 r11：产品绑定 2 层后模型直接结束回合，同一几何的
    早期专题面与中间点层仍叠在图上。产品结果须给出可直接照抄的收口指引，
    且照抄调用确实只保留绑定层。"""
    from app.services.mapspec.lifecycle_engine import (
        InitProjectIntent,
        MapSpecLifecycleEngine,
        UpsertLayerIntent,
    )
    from app.tools.layer_manager import register_layer_management_tools

    register_layer_management_tools(registry)
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(clean_session, InitProjectIntent())
    polygon_fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [
            [[104.0 + i * 0.1, 30.6], [104.08 + i * 0.1, 30.6], [104.08 + i * 0.1, 30.68], [104.0 + i * 0.1, 30.6]]]},
         "properties": {"ratio": 10 + i, "supply": 3 + i}} for i in range(3)
    ]}
    layer_ids = ("result-ratio-fill", "result-supply-points", "result-early-fill")
    for layer_id in layer_ids:
        await engine.apply_mutation(
            clean_session,
            UpsertLayerIntent(
                layer={"id": layer_id, "source": f"s-{layer_id}",
                       "type": "fill" if layer_id.endswith("fill") else "circle",
                       "paint": {"color": "#fed976"}},
                source_data=polygon_fc,
            ),
        )
    # 前端图层面板回显的活动层 —— finalize 的存在性闸门据此解析层 id。
    await session_data_manager.set_map_state(
        clean_session, "layers", [{"id": layer_id} for layer_id in layer_ids])

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "在一张图上同时展示各区需求规模与供给数量，并突出优先补建区域",
         "session_id": clean_session,
         "layer_ids": ["result-ratio-fill", "result-supply-points"],
         "task_hint": "spatial_equity"},
        session_id=clean_session,
    )
    assert res["success"] is True, res.get("message")
    next_action = res["next_action"]
    assert next_action["tool"] == "finalize_display"
    assert next_action["arguments"]["show_refs"] == [
        "result-ratio-fill", "result-supply-points"]

    # 模型照抄指引调用：绑定层保留，未绑定的早期专题面收起。
    closed = await registry.dispatch(
        "finalize_display",
        {**next_action["arguments"], "session_id": clean_session},
        session_id=clean_session,
    )
    assert "error" not in closed, closed
    assert set(closed["final_display"]["desired_state_patched"]) == {
        "result-ratio-fill", "result-supply-points"}
    assert "result-early-fill" in closed["final_display"]["hidden_patched"]


def test_inferred_single_colour_legend_skips_boundary_layers():
    """视觉闭环 QA Case 3 r12：无名边界层被补了单项图例，标题与标签都是
    图层 id（result-call_*），在复合图例里成了噪声。边界语境层（role /
    context_role）单色时不进图例，有没有显示名都一样；非边界单色层沿用
    显示名 → 图层 id 的兜底（既有契约，见 test_map_product_size_legend）；
    match 表达式的分类图例照常。"""
    from app.services.gis_harness.tool_map_product import _categorical_legend_for_layer

    named = {
        "id": "product-9c1e0a72-heatmap", "name": "供需压力·密度热力图",
        "type": "heatmap", "paint": {"color": "#ff3b00"},
    }
    assert _categorical_legend_for_layer(named) == {
        "type": "categorical", "field": "", "title": "供需压力·密度热力图",
        "categories": [{"key": "供需压力·密度热力图", "label": "供需压力·密度热力图",
                        "color": "#ff3b00"}],
    }
    boundary = {
        "id": "result-call_412955fd-1", "name": "成都市边界", "type": "line",
        "paint": {"color": "#2563eb"}, "cartographic_intent": {"role": "boundary"},
    }
    assert _categorical_legend_for_layer(boundary) is None
    assert _categorical_legend_for_layer({
        **boundary, "cartographic_intent": None, "context_role": "boundary",
        "name": None,
    }) is None
    matched = {
        "id": "result-call_9c1e", "type": "fill",
        "paint": {"color": ["match", ["get", "risk"], "high", "#bd0026", "low", "#fed976", "#cccccc"]},
    }
    legend = _categorical_legend_for_layer(matched)
    assert legend["title"] == "risk" and legend["field"] == "risk"
    assert [c["label"] for c in legend["categories"]] == ["high", "low"]


@pytest.mark.asyncio
async def test_map_product_preserves_elevation_profile_panel(registry, clean_session):
    """qa-openapi-b2（Open-6 实证）：terrain_profile 伴生缝 upsert 的
    elevation_profile 面板在后续 webgis_map_product 整表重组合中被静默
    抹掉（#1068(E-7) 保护白名单只覆盖 chart_panel/statistics_panel）。
    分析伴生面板与用户浮动面板同属 additive 组件，必须同等存活。"""
    from app.services.mapspec_store import mapspec_store

    # 预置：模拟 terrain_profile 缝的伴生 upsert。
    pre = await mapspec_store.patch_component(
        clean_session,
        component_id="elevation-profile",
        component_type="elevation_profile",
        options={"profileRef": "ref:profile-test0001", "unit": "m"},
        upsert=True,
        actor="tool:terrain_profile",
    )
    assert pre.get("success") is True

    ref = await session_data_manager.store(clean_session, _point_fc(60), prefix="geojson")
    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": clean_session,
         "primary_ref": ref, "title": "成都市小学分布"},
        session_id=clean_session,
    )
    assert res["success"] is True
    spec = await mapspec_store.get_mapspec(clean_session)
    ids = [c.get("id") for c in (spec.get("layout") or {}).get("components") or []]
    assert "elevation-profile" in ids, (
        f"elevation_profile 伴生面板被产品重组合抹掉: {ids}"
    )
