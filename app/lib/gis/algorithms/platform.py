"""平台域算法包（Quality W2b）—— 平台工具面的绑定契约描述符。

语义（诚实边界）：本域的「算法」是**工具面绑定契约** —— 候选工具是
已注册、可执行的真实工具（runtime_status="native" 指工具面已实现且
绑定契约被 conformance 测试钉住：候选必须真实注册、且显式声明对应
capability）。对应 capability 的 status 保持 **planned**：算法级参数
契约 / 科学元数据 / 分析语义尚未建立，规划器与 AlgorithmResolver 对
planned 能力一律不可派发（resolver 对非 native 能力显式 unavailable）。

新增平台能力 = capability（capabilities/platform.py）+ 绑定描述符
（本模块）+ 绑定 conformance 节点（tests/unit/gis/test_platform_capabilities.py），
三处同增，缺一会被 registry validate / conformance AST 门拒绝。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.algorithm_registry import AlgorithmDescriptor

_CONF = "tests/unit/gis/test_platform_capabilities.py::"


def _platform_binding(cap_id: str, name: str, tools: List[str],
                      assumptions_extra: str = "",
                      deterministic: bool = True) -> AlgorithmDescriptor:
    assumptions = [
        "绑定契约：每个候选工具已在 ToolRegistry 注册，且其描述符显式"
        "声明本能力（conformance 节点逐能力钉住，漂移即红）",
    ]
    if assumptions_extra:
        assumptions.append(assumptions_extra)
    return AlgorithmDescriptor(
        id=f"platform.{cap_id}", name=name,
        capabilities=[cap_id], category="platform",
        tool_candidates=list(tools),
        conformance_tests=[f"{_CONF}test_platform_capability_{cap_id}"],
        runtime_status="native",
        cpu_cost="low", memory_cost="low", io_cost="low",
        preferred_execution_policy="INLINE",
        deterministic=deterministic,
        # RandomSeedPolicy 词表无 "seeded"；非确定性绑定用 "none"（方法无
        # 随机成分的绑定面；外部 provider 非确定性已由 capability 披露）
        random_seed_policy="deterministic" if deterministic else "none",
        crs_class="CRS_AGNOSTIC",
        algorithm_family="platform_surface",
        assumptions=assumptions,
        limitations=[
            "能力语义 planned：算法级参数契约/科学元数据尚未建立；"
            "planned 能力不进入分析派发（resolver 对非 native 能力 unavailable）",
        ],
    )


ALGORITHMS: List[AlgorithmDescriptor] = [
    _platform_binding(
        "map_viewport_control", "地图视口控制（工具面绑定契约）",
        ["fly_to_location", "set_map_view", "reset_map_view",
         "zoom_to_bbox", "zoom_to_layer", "webgis_view_set"],
    ),
    _platform_binding(
        "layer_display_control", "图层显示控制（工具面绑定契约）",
        ["alias_layer", "apply_layer_filter", "display_layer",
         "finalize_display", "remove_layer", "reorder_layer",
         "set_layer_status", "switch_base_layer",
         "update_layer_appearance"],
    ),
    _platform_binding(
        "map_annotation_measurement", "地图标注与量测（工具面绑定契约）",
        ["add_marker", "clear_annotations", "measure_area",
         "measure_distance", "query_map_features"],
    ),
    _platform_binding(
        "thematic_cartography", "专题制图与样式（工具面绑定契约）",
        ["apply_layer_style", "apply_template", "combine_map_theme",
         "control_floating_chart", "create_3d_extrusion_map",
         "create_thematic_map", "list_templates", "webgis_component_update",
         "webgis_layout_set", "webgis_map_combine", "webgis_layer_upsert",
         "webgis_layer_remove", "webgis_map_intent", "webgis_map_product",
         # ADR-0214 D6 组件契约三件 + ADR-0199 场景对 + 模板规划：
         # 同属专题制图 surface，绑定后参与治理派生面（unbacked 分歧消除）。
         "webgis_apply_composition", "webgis_discover_components",
         "webgis_plan_component_replace", "gis_template_plan",
         "plan_map_scene", "set_map_scene",
         # 已实现的组件查询、图件编辑与模板资产面；同属既有绑定契约，
         # 不声明可互换的分析算法，也不改变 capability 的 planned 状态。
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
         "worldbank_choropleth",
         # P3 新增测地覆加：纯几何 GeoJSON 产物，经既有图层事务挂载；
         # 能力保持 planned，不授予分析派发资格。
         "geodesy_overlay"],
    ),
    _platform_binding(
        "map_export_publishing", "地图导出发布（工具面绑定契约）",
        ["export_batch_maps", "export_thematic_map",
         "webgis_cartography_status", "webgis_compile_maplibre",
         "webgis_project_init", "webgis_runtime_validate", "webgis_validate"],
    ),
    _platform_binding(
        "geocoding", "地理编码（工具面绑定契约）",
        ["geocode", "geocode_cn", "batch_geocode_cn",
         "reverse_geocode", "reverse_geocode_cn"],
        assumptions_extra="外部 provider 的可用性由各工具的类型化降级契约保证"
                          "（未配置 key → 结构化错误，见 conformance）",
        deterministic=False,
    ),
    _platform_binding(
        "local_data_query", "本地数据目录与查询（工具面绑定契约）",
        ["get_local_osm_catalog", "get_local_stats_catalog",
         "query_local_osm", "query_local_yearbook",
         "query_osm_buildings", "query_osm_roads",
         # #2410（3fc7a342b）：县域年鉴分级图声明 local_data_query，但候选
         # 清单未随合并同步 → live registry 审计 binding_unbacked 255 > 254
         # （声明了有 producer 的能力却无算法链绑定）。补候选消除登记
         # 分歧；capability 保持 planned，不授予算法派发资格。
         "map_local_yearbook_choropleth"],
    ),
    _platform_binding(
        "data_source_pipeline", "数据源管道（工具面绑定契约）",
        ["aggregate_dataset", "attribute_filter", "connect_data_source",
         "describe_dataset", "fetch_external_json", "inspect_data_source",
         "manage_analysis_asset", "plan_data_query", "query_dataset",
         "refresh_data_source", "search_spatial_catalog"],
    ),
    _platform_binding(
        "plan_workflow_orchestration", "计划与工作流编排（工具面绑定契约）",
        ["cancel_execution_run", "execute_execution_plan", "execute_plan",
         "get_execution_run", "get_plan_status", "propose_plan",
         "rerun_workflow", "save_plan_as_workflow", "validate_execution_plan",
         # ADR-0217（H10）：GISAction dry-run 编译校验同属计划编排面。
         "webgis_action_plan",
         # H05 目录发现三件：规划前的能力发现/复核/运行时五态投影
         #（只读 planning 支撑面，绑定消除 unbacked 分歧）。
         "catalog_discover", "catalog_lookup", "capability_runtime_status",
         # 同一规划支撑面：工具对账、方法/技能咨询与真实工作流生命周期。
         # 候选仅补全工具绑定，不授予 planned 能力算法派发资格。
         "catalog_conformance", "gis_task_classify", "gis_method_qualify",
         "gis_method_rank", "gis_method_explain", "gis_skill_search",
         "gis_skill_detail", "gis_skill_replay_check", "gis_skill_policy",
         "webgis_analysis_workflow_plan", "webgis_analysis_workflow_run",
         "webgis_analysis_workflow_status", "webgis_analysis_workflow_recompute",
         "gis_skill_job_prepare",
         "gis_skill_job_start",
         "gis_skill_job_status",
         "webgis_requirement_compile",
         "webgis_goal_repair_start",
         # 02 任务：方法实验工作台六工具（检视/计划/执行/状态/比较/采纳）
         # —— 同一规划支撑面的科学方法比较编排（capability planned，
         # 绑定只做工具面对账，不授予算法派发资格）。
         "webgis_method_experiment_inspect",
         "webgis_method_experiment_plan",
         "webgis_method_experiment_run",
         "webgis_method_experiment_status",
         "webgis_method_experiment_compare",
         "webgis_method_experiment_adopt",
         # GOAL-20261205-P1（WP5 顺带清偿）：三族新工具注册面已声明
         # plan_workflow_orchestration，但候选清单未随合并同步 →
         # surface-only 契约双向对账红（declarers ⊃ candidates）。
         # 批量产线六工具（#2292 波次）。
         "webgis_batch_cancel",
         "webgis_batch_plan",
         "webgis_batch_results",
         "webgis_batch_retry_child",
         "webgis_batch_status",
         "webgis_batch_submit",
         # 方法实验预测族六工具。
         "webgis_method_experiment_prediction_cancel",
         "webgis_method_experiment_prediction_compare",
         "webgis_method_experiment_prediction_execute",
         "webgis_method_experiment_prediction_plan",
         "webgis_method_experiment_prediction_status",
         # 模型构建器族十二工具（工作台编排面）。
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
         "webgis_model_builder_validate_execution"],
    ),
    _platform_binding(
        "scenario_simulation", "情景推演（工具面绑定契约）",
        ["spatial_decision_v2", "spatial_reasoning", "what_if_simulate"],
        deterministic=False,
    ),
    _platform_binding(
        "meta_tool_surface", "元工具面（工具面绑定契约）",
        ["create_new_skill", "deep_explore", "list_available_tools",
         "refresh_skill_surface", "spawn_subagent", "web_search"],
        deterministic=False,
    ),
    _platform_binding(
        "report_charting", "报告与图表（工具面绑定契约）",
        ["generate_analysis_report", "generate_chart",
         "generate_monitoring_report"],
    ),
    _platform_binding(
        "evidence_map_brief", "证据化地图简报（工具面绑定契约，G11/ADR-0298）",
        ["brief_create_draft", "brief_inspect_evidence", "brief_update_block",
         "brief_preflight", "brief_freeze_release", "brief_export"],
    ),
    _platform_binding(
        "dataset_profiling_quality", "数据画像与质量（工具面绑定契约）",
        ["audit_spatial_quality", "profile_dataset",
         "profile_dataset_semantics", "inspect_dataset_readiness",
         "repair_spatial_dataset", "suggest_analysis_patterns"],
    ),
    _platform_binding(
        "crs_transformation", "坐标系转换（工具面绑定契约）",
        ["reproject_coordinates", "transform_coordinates"],
    ),
    _platform_binding(
        "temporal_filtering", "时间筛选（工具面绑定契约）",
        ["temporal_filter"],
    ),
    _platform_binding(
        "directional_distribution_analysis", "方向分布分析（工具面绑定契约）",
        ["standard_deviational_ellipse"],
    ),
    # ADR-0215（f05）补齐：capability 已登记（capabilities/platform.py）但缺
    # 绑定描述符 → registry validate 报 "no algorithm registered"（TC-07）。
    # 情境重验证依赖会话情境状态，非确定性面。
    _platform_binding(
        "gis_context_revalidation", "情境重验证与 mission 续接（工具面绑定契约）",
        ["webgis_context_bind_mission", "webgis_context_revalidate"],
        deterministic=False,
    ),
    # G3D04：三维表达/地形绑定/相机动作——presentation 面工具绑定契约
    # （能力登记见 capabilities/scene3d.py；科学分析走 terrain.viewshed，
    # 本绑定只覆盖表达编排面，不承载科学元数据）。
    _platform_binding(
        "scene_representation", "三维场景表达决策（工具面绑定契约）",
        ["get_3d_capabilities", "run_3d_analysis"],
    ),
    _platform_binding(
        "terrain_scene_binding", "地形场景绑定（工具面绑定契约）",
        ["apply_scene_representation"],
    ),
    _platform_binding(
        "scene_camera_action", "场景相机动作（工具面绑定契约）",
        ["fly_camera"],
    ),
]
