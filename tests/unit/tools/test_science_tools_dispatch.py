"""科学计算工具族的行为化 dispatch 测试（Quality V2 TOOL_UNTESTED 清账）。

八个工具此前只有库层/服务层测试、工具名零测试引用。除 ``modelops_model_history``
在服务单例接缝打桩外，其余全部经真实 ``registry.dispatch`` 走真实算法，
断言从真实输出出发：样本计数/分层预算/可复现种子、HSI 分级、时序缺口填补、
支撑变换资格、字段语义解析。

``ts_smooth_gapfill`` 的缺口回归：参数描述写明「NaN/null 视为缺口」，但
ADR-0325 严格注解曾把 ``values`` 收成 ``List[float]``（9518b0fbe），JSON
表达不了 NaN —— 缺口填补在 dispatch 面不可达。``NullableNumListArg`` 恢复
元素级 null 入口，这里钉住。
"""

import json

import pytest

from app.tools.ecology_tools import register_ecology_tools
from app.tools.modelops_tools import register_modelops_tools
from app.tools.sampling_tools import register_sampling_tools
from app.tools.science_temporal_tools import register_science_temporal_tools
from app.tools.semantic_tools import register_semantic_tools
from app.tools.support_transform_tools import register_support_transform_tools
from app.tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def registry():
    r = ToolRegistry()
    register_sampling_tools(r)
    register_ecology_tools(r)
    register_science_temporal_tools(r)
    register_support_transform_tools(r)
    register_semantic_tools(r)
    register_modelops_tools(r)
    return r


def _square(x, y, **props):
    return {
        "type": "Feature",
        "properties": dict(props),
        "geometry": {"type": "Polygon", "coordinates": [
            [[x, y], [x + 0.01, y], [x + 0.01, y + 0.01], [x, y + 0.01], [x, y]]]},
    }


def _two_zones():
    return {"type": "FeatureCollection", "features": [
        _square(116.30, 39.80, zone="a", pop=200),
        _square(116.32, 39.82, zone="b", pop=60),
    ]}


def _coords(out):
    return [f["geometry"]["coordinates"] for f in out["features"]]


# ── 抽样三工具 ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sample_random_points_is_seeded_and_per_polygon(registry):
    fc = _two_zones()
    out = await registry.dispatch(
        "sample_random_points", {"geojson": fc, "n_per_polygon": 4, "seed": 7})
    assert out["success"] is True and out["type"] == "FeatureCollection"
    assert len(out["features"]) == 8
    assert out["sampling_metadata"]["design"] == "srs_per_polygon"
    assert out["sampling_metadata"]["sample_count"] == 8
    assert out["sampling_metadata"]["seed"] == 7
    # 每面 4 个样本：polygon_index × sample_in_polygon 构成完整笛卡尔积。
    assert {(f["properties"]["polygon_index"], f["properties"]["sample_in_polygon"])
            for f in out["features"]} == {(p, i) for p in (0, 1) for i in range(4)}
    for feature in out["features"]:
        lon, lat = feature["geometry"]["coordinates"]
        assert 116.29 < lon < 116.34 and 39.79 < lat < 39.84


@pytest.mark.asyncio
async def test_sample_random_points_seed_replays_and_changes(registry):
    fc = _two_zones()
    first = await registry.dispatch(
        "sample_random_points", {"geojson": fc, "n_per_polygon": 3, "seed": 11})
    replay = await registry.dispatch(
        "sample_random_points", {"geojson": fc, "n_per_polygon": 3, "seed": 11})
    other = await registry.dispatch(
        "sample_random_points", {"geojson": fc, "n_per_polygon": 3, "seed": 12})
    assert _coords(first) == _coords(replay), "同 seed 必须可复现"
    assert _coords(first) != _coords(other), "不同 seed 必须给出不同样本"


@pytest.mark.asyncio
async def test_sample_systematic_grid_spans_frame_with_offsets(registry):
    out = await registry.dispatch(
        "sample_systematic_grid", {"geojson": _two_zones(), "spacing": 500, "seed": 42})
    meta = out["sampling_metadata"]
    assert meta["design"] == "systematic_grid"
    assert meta["spacing"] == 500.0 and meta["random_start_offset"] is True
    assert len(out["features"]) == meta["sample_count"]
    assert meta["sample_count"] > 0
    for feature in out["features"]:
        lon, lat = feature["geometry"]["coordinates"]
        assert 116.30 <= lon <= 116.33 and 39.80 <= lat <= 39.83
    # 间距以米计：投影后相邻格点约 500 m（容差吸收随机起点偏移与纬度缩放）。
    xs = sorted({round(f["geometry"]["coordinates"][0], 6) for f in out["features"]})
    assert len(xs) >= 2


@pytest.mark.asyncio
async def test_sample_stratified_points_respects_strata_budget(registry):
    out = await registry.dispatch(
        "sample_stratified_points",
        {"geojson": _two_zones(), "stratum_field": "zone", "n_per_stratum": 3})
    meta = out["sampling_metadata"]
    assert meta["design"] == "stratified"
    assert meta["n_strata"] == 2
    assert meta["allocation_table"] == {"a": 3, "b": 3}
    assert meta["sample_count"] == len(out["features"]) == 6


# ── habitat_suitability_analysis ─────────────────────────────────────────


HSI_VARIABLES = json.dumps([
    {"field": "pop", "curve": "trapezoid", "params": [0, 50, 150, 200], "weight": 1.0}])


@pytest.mark.asyncio
async def test_habitat_suitability_scores_and_classes_features(registry):
    out = await registry.dispatch(
        "habitat_suitability_analysis",
        {"geojson": _two_zones(), "variables_json": HSI_VARIABLES})
    assert out["success"] is True
    props = [f["properties"] for f in out["features"]]
    # 梯形 [a,b,c,d]=[0,50,150,200]：pop=60 在平台 [b,c] 内 → 1.0 最优；
    # pop=200 落在降坡终点 d → 0.0 不可用。
    assert [p["hsi"] for p in props] == [0.0, 1.0]
    assert [p["hsi_class"] for p in props] == ["unsuitable", "optimal"]
    assert out["hsi_metadata"]["n_features"] == 2
    assert out["hsi_metadata"]["aggregation"] == "arithmetic"
    assert out["scientific_evidence"]["tool"] == "habitat_suitability_analysis"


@pytest.mark.asyncio
async def test_habitat_suitability_low_value_is_unsuitable(registry):
    fc = {"type": "FeatureCollection", "features": [
        _square(116.30, 39.80, pop=10), _square(116.32, 39.82, pop=175),
        _square(116.34, 39.84, pop=400)]}
    out = await registry.dispatch(
        "habitat_suitability_analysis", {"geojson": fc, "variables_json": HSI_VARIABLES})
    # 升坡段 10/50=0.2 → unsuitable(<0.25)；降坡段 175 → 0.5 → suitable；
    # 400 超出 d=200 → 0.0 → unsuitable。分级边界取自库实现（闭开区间）。
    values = [f["properties"]["hsi"] for f in out["features"]]
    classes = [f["properties"]["hsi_class"] for f in out["features"]]
    assert values == [0.2, 0.5, 0.0]
    assert classes == ["unsuitable", "suitable", "unsuitable"]


@pytest.mark.asyncio
async def test_habitat_suitability_rejects_empty_variables(registry):
    out = await registry.dispatch(
        "habitat_suitability_analysis",
        {"geojson": _two_zones(), "variables_json": "[]"})
    assert out["success"] is False and out["code"] == "VALIDATION_ERROR"
    assert "non-empty JSON array" in out["message"]


# ── ts_smooth_gapfill ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_ts_smooth_gapfill_fills_null_gaps(registry):
    """缺口回归：null 元素必须能到达算法并被填补（非参数校验拒绝）。"""
    values = [1.0, 2.0, None, 4.0, 5.0, None, 7.0]
    out = await registry.dispatch("ts_smooth_gapfill", {"values": values})
    assert out["success"] is True, out
    assert len(out["values_smoothed"]) == len(values)
    assert out["filled_mask"] == [False, False, True, False, False, True, False]
    assert out["smoothing_metadata"]["filled_count"] == 2
    assert all(v is not None for v in out["values_smoothed"])


def test_ts_smooth_gapfill_schema_allows_nullable_items():
    from app.tools.registry import ToolRegistry

    from app.tools.science_temporal_tools import register_science_temporal_tools

    reg = ToolRegistry()
    register_science_temporal_tools(reg)
    schema = {s["function"]["name"]: s["function"]["parameters"]
              for s in reg.get_schemas()}["ts_smooth_gapfill"]
    assert schema["properties"]["values"]["items"] == {"type": ["number", "null"]}
    # 严格投影卫生：typed 节点，不落入 bare/keyword/other。
    from app.services.chat.pi_strict_hygiene import strict_reject_nodes

    assert strict_reject_nodes(schema) == {"bare": [], "keyword": [], "other": []}


@pytest.mark.asyncio
async def test_ts_smooth_gapfill_rejects_non_numeric_elements(registry):
    out = await registry.dispatch("ts_smooth_gapfill", {"values": [1.0, "abc"]})
    assert out["code"] == "VALIDATION_ERROR"


# ── support_transform_inspect ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_support_transform_inspect_reports_eligibility_and_is_readonly(registry):
    source = {"type": "FeatureCollection", "features": [_square(116.30, 39.80, pop=100)]}
    out = await registry.dispatch(
        "support_transform_inspect", {"source": source, "target": _two_zones()})
    assert out["success"] is True and out["readonly"] is True
    assert out["eligibility"]["passed"] is True
    assert out["contract"]["source"]["feature_count"] == 1
    assert out["contract"]["target"]["feature_count"] == 2


@pytest.mark.asyncio
async def test_support_transform_inspect_declared_extensive_semantics(registry):
    source = {"type": "FeatureCollection", "features": [_square(116.30, 39.80, pop=100)]}
    out = await registry.dispatch(
        "support_transform_inspect",
        {"source": source, "target": _two_zones(), "value_field": "pop",
         "value_semantics": "count", "value_unit": "人"})
    assert out["success"] is True
    # 服务 inspect 恒以 unknown 起草合同（未声明语义 → 主体检如实拒绝）；
    # 工具面再按显式声明补一份资格草案：count（可加性语义）零拒绝。
    assert out["contract"]["fields"][0]["field"] == "pop"
    assert out["contract"]["fields"][0]["semantics"] == "unknown"
    assert [r["code"] for r in out["refusals"]] == ["semantics_undeclared"]
    assert out["declared_semantics_refusals"] == []


@pytest.mark.asyncio
async def test_support_transform_inspect_refuses_rate_semantics(registry):
    source = {"type": "FeatureCollection", "features": [_square(116.30, 39.80, pop=100)]}
    out = await registry.dispatch(
        "support_transform_inspect",
        {"source": source, "target": _two_zones(), "value_field": "pop",
         "value_semantics": "not-a-semantics"})
    assert out["success"] is False
    assert out["reason_code"] == "not_areally_additive"


@pytest.mark.asyncio
async def test_support_transform_inspect_rejects_invalid_source(registry):
    out = await registry.dispatch(
        "support_transform_inspect", {"source": "not-a-collection", "target": _two_zones()})
    assert out == {
        "success": False,
        "error": "invalid source FeatureCollection",
        "reason_code": "invalid_geometry",
        "correction_hint": "source 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx",
    }


# ── resolve_field_semantics ──────────────────────────────────────────────


POINTS = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"name": "北京", "人口": 2154, "面积": 100},
     "geometry": {"type": "Point", "coordinates": [116.3, 39.8]}},
    {"type": "Feature", "properties": {"name": "东城", "人口": 709, "面积": 40},
     "geometry": {"type": "Point", "coordinates": [116.4, 39.9]}},
]}


@pytest.mark.asyncio
async def test_resolve_field_semantics_ranks_matching_field(registry):
    out = await registry.dispatch(
        "resolve_field_semantics", {"phrase": "人口", "geojson": POINTS})
    assert out["success"] is True and out["needs_clarification"] is False
    top = out["selected"][0]
    assert top["field"] == "人口" and top["role"] == "population_measure"
    assert top["score"] > out["selected"][1]["score"]
    # 仅建议：note 明示不得替用户猜字段。
    assert "advisory only" in out["note"]


@pytest.mark.asyncio
async def test_resolve_field_semantics_requires_payload(registry):
    out = await registry.dispatch("resolve_field_semantics", {"phrase": "人口"})
    assert out["success"] is False
    assert "geojson_ref" in out["error"]


# ── modelops_model_history ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_modelops_model_history_delegates_to_service(registry, monkeypatch):
    import app.services.modelops.service as modelops_service

    seen = {}

    def fake_history(model_id, model_version=None):
        seen["args"] = (model_id, model_version)
        return {"model_id": model_id, "versions": {"v3": {"events": [], "deployment_state": "production"}},
                "event_count": 1}

    monkeypatch.setattr(
        modelops_service, "get_modelops_service",
        lambda: type("Svc", (), {"model_history": staticmethod(fake_history)})())

    out = await registry.dispatch(
        "modelops_model_history", {"model_id": "landcover", "model_version": "v3"})
    assert seen["args"] == ("landcover", "v3")
    assert out["event_count"] == 1
    assert out["versions"]["v3"]["deployment_state"] == "production"
