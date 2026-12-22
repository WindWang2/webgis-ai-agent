"""平台能力绑定契约 conformance（Quality W2b）。

15 个 platform.* 能力（status=planned）的绑定契约测试：每个能力一个
节点，钉住三件事 ——
1. capability 已注册且状态诚实为 planned（不伪装 native 分析能力）；
2. 对应 platform.* 绑定算法存在、候选非空，且候选全部是真实注册工具；
3. 每个候选工具的描述符**显式声明**该 capability（声明/绑定双向一致，
   工具改名/移除/声明漂移都会在这里红）。

节点 id 被 app/lib/gis/algorithms/platform.py 的 conformance_tests
引用，受 registry 的 AST 节点级存在性校验约束。
"""
from __future__ import annotations

import pytest

# (capability_id, 绑定候选工具) —— 与 app/lib/gis/algorithms/platform.py
# 逐字对齐（测试侧冗余一份是刻意的：双向漂移都能被抓住）。
PLATFORM_BINDINGS = {
    "evidence_map_brief": [
        "brief_create_draft", "brief_inspect_evidence", "brief_update_block",
        "brief_preflight", "brief_freeze_release", "brief_export"],
    "map_viewport_control": [
        "fly_to_location", "set_map_view", "reset_map_view",
        "zoom_to_bbox", "zoom_to_layer", "webgis_view_set"],
    "layer_display_control": [
        "alias_layer", "apply_layer_filter", "display_layer",
        "finalize_display", "remove_layer", "reorder_layer",
        "set_layer_status", "switch_base_layer",
        "update_layer_appearance"],
    "map_annotation_measurement": [
        "add_marker", "clear_annotations", "measure_area",
        "measure_distance", "query_map_features"],
    "thematic_cartography": [
        "apply_layer_style", "apply_template", "combine_map_theme",
        "control_floating_chart", "create_3d_extrusion_map",
        "create_thematic_map", "list_templates", "webgis_component_update",
        "webgis_layout_set", "webgis_map_combine", "webgis_layer_upsert",
        "webgis_layer_remove", "webgis_map_intent", "webgis_map_product",
        "webgis_apply_composition", "webgis_discover_components",
        "webgis_plan_component_replace", "gis_template_plan",
        "plan_map_scene", "set_map_scene",
        "gis_component_query", "add_tile_service_layer", "set_scene_assets",
        "webgis_compile_map_plan", "webgis_map_design_select",
        "webgis_product_edit", "webgis_list_composition_template_assets",
        "webgis_save_composition_template",
        "webgis_thematic_style_inspect",
        "webgis_thematic_style_preview",
        "webgis_thematic_style_apply",
        "webgis_bivariate_reliability_inspect",
        "webgis_bivariate_reliability_preview",
        "webgis_bivariate_reliability_apply",
        "webgis_dorling_cartogram_inspect",
        "webgis_dorling_cartogram_plan",
        "webgis_dorling_cartogram_run",
        "webgis_dorling_cartogram_status",
        "webgis_dorling_cartogram_apply",
        "webgis_dorling_cartogram_export",
        # 674d5514a（#2462 Open-5）：worldbank_choropleth 声明
        # capabilities=("thematic_cartography",) 进入平台绑定投影。
        "worldbank_choropleth",
        # P3 测地覆加：GeoJSON 产物经既有图层事务挂载。
        "geodesy_overlay"],
    "map_export_publishing": [
        "export_batch_maps", "export_thematic_map",
        "webgis_cartography_status", "webgis_compile_maplibre",
        "webgis_project_init", "webgis_runtime_validate", "webgis_validate"],
    "geocoding": [
        "geocode", "geocode_cn", "batch_geocode_cn",
        "reverse_geocode", "reverse_geocode_cn"],
    "local_data_query": [
        "get_local_osm_catalog", "get_local_stats_catalog",
        "query_local_osm", "query_local_yearbook",
        "query_osm_buildings", "query_osm_roads",
        # #2410 年鉴分级图的候选同步（与 algorithms/platform.py 孪生清单一致）
        "map_local_yearbook_choropleth"],
    "data_source_pipeline": [
        "aggregate_dataset", "attribute_filter", "connect_data_source",
        "describe_dataset", "fetch_external_json", "inspect_data_source",
        "manage_analysis_asset", "plan_data_query", "query_dataset",
        "refresh_data_source", "search_spatial_catalog"],
    "plan_workflow_orchestration": [
        "cancel_execution_run", "execute_execution_plan", "execute_plan",
        "get_execution_run", "get_plan_status", "propose_plan",
        "rerun_workflow", "save_plan_as_workflow", "validate_execution_plan",
        "webgis_action_plan", "catalog_discover", "catalog_lookup",
        "capability_runtime_status", "catalog_conformance", "gis_task_classify",
        "gis_method_qualify", "gis_method_rank", "gis_method_explain",
        "gis_skill_search", "gis_skill_detail", "gis_skill_replay_check",
        "gis_skill_policy", "webgis_analysis_workflow_plan",
        "webgis_analysis_workflow_run", "webgis_analysis_workflow_status",
        "webgis_analysis_workflow_recompute",
        "gis_skill_job_prepare",
        "gis_skill_job_start",
        "gis_skill_job_status",
        "webgis_requirement_compile",
        "webgis_goal_repair_start",
        # 02 任务：方法实验工作台六工具（与 algorithms/platform.py 声明一致，
        # 测试侧冗余清单防两处漂移）。
        # WP5 顺带清偿：batch 产线 / method_experiment_prediction / 模型构建器
        # 三族新工具（声明面在 tools 侧，候选同步见 algorithms/platform.py）。
        "webgis_batch_cancel", "webgis_batch_plan", "webgis_batch_results",
        "webgis_batch_retry_child", "webgis_batch_status", "webgis_batch_submit",
        "webgis_method_experiment_prediction_cancel",
        "webgis_method_experiment_prediction_compare",
        "webgis_method_experiment_prediction_execute",
        "webgis_method_experiment_prediction_plan",
        "webgis_method_experiment_prediction_status",
        "webgis_model_builder_capabilities",
        "webgis_model_builder_create_draft",
        "webgis_model_builder_create_draft_from_trace",
        "webgis_model_builder_deprecate",
        "webgis_model_builder_find_reusable",
        "webgis_model_builder_inspect",
        "webgis_model_builder_instantiate_run",
        "webgis_model_builder_list_models",
        "webgis_model_builder_patch",
        "webgis_model_builder_preview_trace",
        "webgis_model_builder_publish",
        "webgis_model_builder_validate",
        "webgis_model_builder_validate_execution",
        "webgis_method_experiment_inspect",
        "webgis_method_experiment_plan",
        "webgis_method_experiment_run",
        "webgis_method_experiment_status",
        "webgis_method_experiment_compare",
        "webgis_method_experiment_adopt"],
    "scenario_simulation": [
        "spatial_decision_v2", "spatial_reasoning", "what_if_simulate"],
    "meta_tool_surface": [
        "create_new_skill", "deep_explore", "list_available_tools",
        "refresh_skill_surface", "spawn_subagent", "web_search"],
    "report_charting": [
        "generate_analysis_report", "generate_chart",
        "generate_monitoring_report"],
    "dataset_profiling_quality": [
        "audit_spatial_quality", "profile_dataset",
        "profile_dataset_semantics", "inspect_dataset_readiness",
        "repair_spatial_dataset", "suggest_analysis_patterns"],
    "crs_transformation": [
        "reproject_coordinates", "transform_coordinates"],
    "temporal_filtering": [
        "temporal_filter"],
    "directional_distribution_analysis": [
        "standard_deviational_ellipse"],
    # ADR-0215（f05）：与 app/lib/gis/algorithms/platform.py 逐字对齐
    "gis_context_revalidation": [
        "webgis_context_bind_mission", "webgis_context_revalidate"],
    # G3D04：三维表达编排面（成员互斥：apply 归地形绑定组，fly 归相机组）
    "scene_representation": ["get_3d_capabilities", "run_3d_analysis"],
    "terrain_scene_binding": ["apply_scene_representation"],
    "scene_camera_action": ["fly_camera"],
}

# 平台绑定声明的全集（防工具在域间漂移：同一工具只能声明一个平台能力）
_ALL_DECLARED = sorted(t for members in PLATFORM_BINDINGS.values() for t in members)


@pytest.fixture(scope="module")
def live_registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    return reg


def _assert_binding(cap_id: str, live_registry) -> list[str]:
    from app.lib.gis.algorithm_registry import get_algorithm_registry
    from app.lib.gis.capability_registry import get_capability_registry

    cap_reg = get_capability_registry()
    algo_reg = get_algorithm_registry()

    # 1) capability 诚实 planned
    assert cap_reg.has(cap_id), f"capability {cap_id} 未注册"
    assert cap_reg.get(cap_id).status == "planned", (
        f"{cap_id}: 平台能力必须保持 planned（算法级契约未建立）")

    # 2) 绑定算法存在、候选非空且全部真实注册
    algo_id = f"platform.{cap_id}"
    assert algo_reg.has(algo_id), f"{algo_id} 未注册"
    algo = algo_reg.get(algo_id)
    assert algo.tool_candidates, f"{algo_id} 无候选"
    missing = [t for t in algo.tool_candidates if not live_registry.has(t)]
    assert not missing, f"{algo_id} 候选未注册: {missing}"

    # 3) 每个候选工具显式声明该 capability（双向一致）
    undeclared = [
        t for t in algo.tool_candidates
        if cap_id not in live_registry.metadata(t).get("capabilities", ())
    ]
    assert not undeclared, f"{algo_id} 候选未声明 capability {cap_id}: {undeclared}"

    # 注册名须持有真实函数，不能仅有描述符/算法投影或占位名称。
    assert all(callable(live_registry._tools[t]) for t in algo.tool_candidates)
    assert all(getattr(live_registry._tools[t], "func", live_registry._tools[t]).__module__.startswith("app.")
               for t in algo.tool_candidates)

    # 测试侧冗余清单与描述符一致（防两处漂移）
    candidates = sorted(algo.tool_candidates)
    assert candidates == sorted(PLATFORM_BINDINGS[cap_id])
    return candidates


def test_platform_capability_map_viewport_control(live_registry):
    assert _assert_binding("map_viewport_control", live_registry), "map_viewport_control 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_layer_display_control(live_registry):
    assert _assert_binding("layer_display_control", live_registry), "layer_display_control 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_map_annotation_measurement(live_registry):
    assert _assert_binding("map_annotation_measurement", live_registry), "map_annotation_measurement 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_thematic_cartography(live_registry):
    assert _assert_binding("thematic_cartography", live_registry), "thematic_cartography 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_map_export_publishing(live_registry):
    assert _assert_binding("map_export_publishing", live_registry), "map_export_publishing 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_geocoding(live_registry):
    assert _assert_binding("geocoding", live_registry), "geocoding 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_local_data_query(live_registry):
    assert _assert_binding("local_data_query", live_registry), "local_data_query 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_data_source_pipeline(live_registry):
    assert _assert_binding("data_source_pipeline", live_registry), "data_source_pipeline 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_plan_workflow_orchestration(live_registry):
    assert _assert_binding("plan_workflow_orchestration", live_registry), "plan_workflow_orchestration 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_scenario_simulation(live_registry):
    assert _assert_binding("scenario_simulation", live_registry), "scenario_simulation 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_meta_tool_surface(live_registry):
    assert _assert_binding("meta_tool_surface", live_registry), "meta_tool_surface 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_report_charting(live_registry):
    assert _assert_binding("report_charting", live_registry), "report_charting 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_dataset_profiling_quality(live_registry):
    assert _assert_binding("dataset_profiling_quality", live_registry), "dataset_profiling_quality 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_crs_transformation(live_registry):
    assert _assert_binding("crs_transformation", live_registry), "crs_transformation 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_temporal_filtering(live_registry):
    assert _assert_binding("temporal_filtering", live_registry), "temporal_filtering 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_directional_distribution_analysis(live_registry):
    assert _assert_binding("directional_distribution_analysis", live_registry), "directional_distribution_analysis 应解析出非空且全部真实注册的工具候选"


def test_platform_capability_scene_representation(live_registry):
    _assert_binding("scene_representation", live_registry)
    assert PLATFORM_BINDINGS["scene_representation"], "Scene capabilities must expose tools"


def test_platform_capability_terrain_scene_binding(live_registry):
    _assert_binding("terrain_scene_binding", live_registry)
    assert PLATFORM_BINDINGS["terrain_scene_binding"], "Scene capabilities must expose tools"


def test_platform_capability_scene_camera_action(live_registry):
    _assert_binding("scene_camera_action", live_registry)
    assert PLATFORM_BINDINGS["scene_camera_action"], "Scene capabilities must expose tools"


def test_platform_capability_gis_context_revalidation(live_registry):
    _assert_binding("gis_context_revalidation", live_registry)
    # 直接断言（debt ratchet：测试体不得 assertless）—— ADR-0215 新能力
    # 必须在测试侧冗余清单里成对登记。
    assert "gis_context_revalidation" in PLATFORM_BINDINGS
    from app.lib.gis.algorithm_registry import get_algorithm_registry

    assert get_algorithm_registry().get("platform.gis_context_revalidation") is not None


def test_platform_bindings_are_exhaustive_and_disjoint(live_registry):
    """绑定清单互不重叠（同一工具只归属一个平台能力），且每个绑定
    工具在 live registry 恰好声明一个平台 capability（原生 GIS 能力
    声明不受此约束）。"""
    seen: dict[str, str] = {}
    for cap_id, members in PLATFORM_BINDINGS.items():
        for t in members:
            assert t not in seen, f"{t} 同时出现在 {seen[t]} 与 {cap_id}"
            seen[t] = cap_id

    declared = [
        t for t in _ALL_DECLARED
        if any(c in PLATFORM_BINDINGS
               for c in live_registry.descriptor(t).capabilities)
    ]
    assert sorted(declared) == _ALL_DECLARED, (
        f"平台能力声明漂移: {sorted(set(declared) ^ set(_ALL_DECLARED))}")


def test_platform_capabilities_never_native_and_resolver_refuses():
    """planned 平台能力绝不允许被解析器当可执行分析派发。"""
    from app.lib.gis.algorithm_resolver import get_algorithm_resolver
    from app.lib.gis.capabilities import iter_capability_packs

    planned = {
        c.id for pack in iter_capability_packs() for c in pack
        if c.id in PLATFORM_BINDINGS
    }
    assert planned == set(PLATFORM_BINDINGS), "平台能力必须全部 planned"
    resolver = get_algorithm_resolver()
    for cap_id in sorted(planned):
        resolution = resolver.resolve(cap_id)
        assert resolution.status == "unavailable", (
            f"{cap_id} 被解析为 {resolution.status}（planned 不得派发）")
        assert resolution.reason == "capability_planned"


@pytest.mark.parametrize("cap_id", [
    "thematic_cartography", "plan_workflow_orchestration",
])
def test_extended_platform_bindings_preserve_surface_only_contract(cap_id, live_registry):
    """补齐真实工具绑定，不新建算法、不伪装为可互换的科学分析入口。"""
    from app.lib.gis.algorithm_registry import get_algorithm_registry
    from app.lib.gis.algorithm_resolver import get_algorithm_resolver
    from app.lib.gis.capability_registry import get_capability_registry

    algorithms = get_algorithm_registry()
    matching_ids = [
        aid for aid in algorithms.all_ids
        if cap_id in algorithms.get(aid).capabilities
    ]
    # 每族仍只有原有的一个绑定描述符，不能用新增占位算法消除 warning。
    assert matching_ids == [f"platform.{cap_id}"]
    algo = algorithms.get(matching_ids[0])
    assert algo.algorithm_family == "platform_surface"
    assert algo.parameter_contract_ref == ""
    assert algo.input_artifact_types == []
    assert algo.output_artifact_type == ""
    assert algo.required_fields == []
    assert algo.geometry_requirements == []
    assert algo.scientific_preconditions == []
    assert algo.scientific_status == ""

    # 双向核对原始声明，避免 descriptor 的算法派生能力自证通过。
    declared = {
        name for name in live_registry.list_tools()
        if cap_id in live_registry.metadata(name).get("capabilities", ())
    }
    assert set(algo.tool_candidates) == declared
    assert get_capability_registry().get(cap_id).status == "planned"
    resolution = get_algorithm_resolver().resolve(cap_id)
    assert resolution.status == "unavailable"
    assert resolution.reason == "capability_planned"


def test_platform_capability_evidence_map_brief(live_registry):
    assert _assert_binding("evidence_map_brief", live_registry), "evidence_map_brief 应解析出非空且全部真实注册的工具候选"
