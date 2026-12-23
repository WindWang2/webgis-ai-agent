"""工具注册初始化"""
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

# 延迟导入，避免模块加载时触发 heavy 依赖
_TOOL_MODULES = [
    ("app.tools.geocoding", "register_geocoding_tools"),
    ("app.tools.osm", "register_osm_tools"),
    ("app.tools.osrm_routing", "register_osrm_tools"),
    ("app.tools.trip_planning", "register_trip_tools"),
    ("app.tools.weather_tools", "register_weather_tools"),
    ("app.tools.public_fetch_tools", "register_public_fetch_tools"),
    ("app.tools.storymap_tools", "register_storymap_tools"),
    ("app.tools.geodesy_overlay_tools", "register_geodesy_overlay_tools"),
    ("app.tools.biodiversity_tools", "register_biodiversity_tools"),
    ("app.tools.worldbank_tools", "register_worldbank_tools"),
    ("app.tools.valhalla_tools", "register_valhalla_tools"),
    ("app.tools.stac_imagery_tools", "register_stac_imagery_tools"),
    ("app.tools.dorling_tools", "register_dorling_tools"),
    ("app.tools.solar_shadow_tools", "register_solar_shadow_tools"),
    ("app.tools.spatial", "register_spatial_tools"),
    ("app.tools.advanced_spatial", "register_advanced_spatial_tools"),
    ("app.tools.layer_manager", "register_layer_management_tools"),
    ("app.tools.remote_sensing", "register_rs_tools"),
    ("app.tools.chart", "register_chart_tools"),
    ("app.tools.cartography", "register_cartography_tools"),
    ("app.tools.map_view", "register_map_view_tools"),
    # Track A（ADR-0278）：地图表现层操作事务 —— preview/commit/回执
    ("app.tools.map_operations_tools", "register_map_operation_tools"),
    # ADR-0285：交互情境 scope —— 当前/历史选择 → 受验证分析输入（只读）
    ("app.tools.interaction_scope_tools", "register_interaction_scope_tools"),
    # GOAL-20261128-04：视图历史 —— 历史指代解析/范围再验证/可控恢复/命名锚点
    ("app.tools.view_history_tools", "register_view_history_tools"),
    # G36（ADR-0291）：视觉证据读取 —— 会话已授权图片证据 → 摘要 + 原生 ImageContent
    ("app.tools.visual_context_tools", "register_visual_context_tools"),
    # GOAL 04：多尺度表达档案 —— inspect/preview/apply（scale_profile.v1）
    ("app.tools.scale_profile_tools", "register_scale_profile_tools"),
    # G27：多尺度表达策略生产接线 —— inspect + 局部 CAS apply
    ("app.tools.scale_portrayal_tools", "register_scale_portrayal_tools"),
    # GOAL 04 WP5：纸面目标比例尺制图综合 —— inspect/preview/apply
    # （paper_scale.v1 + 冻结计划 + QA fail-closed）
    ("app.tools.paper_scale_tools", "register_paper_scale_tools"),
    # F12（ADR-0260）：Map Plan Compiler —— MapPlanIR → 最小 MapSpec mutations
    ("app.tools.map_plan_tools", "register_map_plan_tools"),
    # H10（ADR-0217）：GISAction IR —— typed 执行计划 dry-run/收敛指标面
    ("app.tools.gis_action_tools", "register_gis_action_tools"),
    ("app.tools.annotation", "register_annotation_tools"),
    ("app.tools.nature_resources", "register_nature_resource_tools"),
    # 批量图册发布（atlas durable job 提交面）
    ("app.tools.atlas_export_tools", "register_atlas_export_tools"),
    # GOAL-20261130-05（ADR-0313）：有界参数批次生产（plan/submit/status/
    # cancel/retry_child/results 六工具族；与 REST /batch-runs 同服务面）
    ("app.tools.batch_production_tools", "register_batch_production_tools"),
    # 04 线（GOAL-20261127-04）：交互式只读地图发布 —— inspect/prepare/draft/validate
    # （全只读/私有草稿；发布与链接签发是作者显式动作，工具族不提供）
    ("app.tools.publication_tools", "register_publication_tools"),
    # G16（v2.1）：要素级标注 authoring —— inspect / author（统一写路径）
    ("app.tools.label_authoring_tools", "register_label_authoring_tools"),
    ("app.tools.upload_tools", "register_upload_tools"),
    ("app.tools.web_crawler", "register_crawler_tools"),
    ("app.tools.chinese_maps", "register_chinese_map_tools"),
    ("app.tools.local_admin", "register_local_admin_tools"),
    ("app.tools.local_osm", "register_local_osm_tools"),
    ("app.tools.local_stats", "register_local_stats_tools"),
    ("app.tools.spatial_stats", "register_spatial_stats_tools"),
    # Science V6：空间抽样工具面（Goal 07 新域，独立模块防并发冲突）
    ("app.tools.sampling_tools", "register_sampling_tools"),
    # /goal 03：持久数据要素编辑工具面（preview/commit/history）
    ("app.tools.feature_edit_tools", "register_feature_edit_tools"),
    # G31：跨图层拓扑工作台工具面（ruleset/run/findings/repair preview）
    ("app.tools.topology_workbench_tools", "register_topology_workbench_tools"),
    # G38：数据关联与空间富集作者工具面（describe/plan/preview/execute/status/result）
    ("app.tools.data_join_authoring_tools", "register_data_join_authoring_tools"),
    # 多源实体融合工具面（describe/plan/preview/execute/status/review/decide/commit/result/refresh）
    ("app.tools.data_fusion_authoring_tools", "register_data_fusion_authoring_tools"),
    ("app.tools.coordinate_operations_tools", "register_coordinate_operations_tools"),
    ("app.tools.field_contracts_tools", "register_field_contracts_tools"),  # G44
    # G47：Dorling 圆面积 cartogram 作者（inspect/plan/run/status/apply/export）
    ("app.tools.cartogram_tools", "register_cartogram_tools"),
    # G32：持久要素变更提案工具面（起草/列表/差异/rebase 预览 —— 无批准权）
    ("app.tools.feature_proposal_tools", "register_feature_proposal_tools"),

    # Science V6：生态分析工具面（Goal 07 新域，独立模块防并发冲突）
    ("app.tools.ecology_tools", "register_ecology_tools"),
    ("app.tools.point_pattern_tools", "register_point_pattern_tools"),
    ("app.tools.terrain_analysis", "register_terrain_tools"),
    ("app.tools.raster_tools_cog", "register_raster_cog_tools"),
    # ("app.tools.interpolation_network", "register_interpolation_network_tools"), # Deleted in v3.4 refactor
    ("app.tools.report", "register_report_tools"),
    # G11（ADR-0298）：证据化地图简报工具面（草稿/证据/编辑/预检/发布/导出）
    ("app.tools.brief_tools", "register_brief_tools"),
    ("app.tools.change_detection", "register_change_detection_tools"),
    ("app.tools.monitoring_report", "register_monitoring_report_tools"),
    ("app.tools.skills", "register_skill_tools"),
    # ADR-0100: 如实的技能面刷新（注册表层可热刷；native 面冻结于 spawn）。
    ("app.tools.skill_surface_refresh", "register_skill_surface_refresh"),
    ("app.tools.explorer_tools", "register_explorer_tools"),
    ("app.tools.coord_transform", "register_coord_transform_tools"),
    ("app.tools.coord_transform", "register_epsg_transform_tools"),
    ("app.tools.plan_mode", "register_plan_mode_tools"),
    ("app.tools.subagent", "register_subagent_tools"),
    ("app.tools.meta_tools", "register_meta_tools"),
    ("app.tools.cartography_tools", "register_mapspec_cartography_tools"),
    ("app.tools.templates", "register_template_tools"),
    ("app.services.gis_harness.tools", "register_gis_harness_tools"),
    # Epic 11：方法知识只读工具面（classify/qualify/rank/explain/plan/query）
    ("app.services.gis_harness.knowledge_tools", "register_knowledge_tools"),
    # ADR-0182：GIS Skill Library 只读工具面（search/detail/replay_check）
    ("app.tools.skill_library_tools", "register_skill_library_tools"),
    # G30：技能作业执行面（prepare/start/status；与知识咨询面同注册模式）。
    ("app.tools.skill_job_tools", "register_skill_job_tools"),
    ("app.tools.project_tools", "register_project_tools"),
    ("app.tools.network_tools", "register_network_tools"),
    ("app.tools.temporal_tools", "register_temporal_tools"),
    # GOAL-20261129-03：时变交通网络/时段可达性工具面（独立模块防并发冲突）。
    ("app.tools.temporal_network_tools", "register_temporal_network_tools"),
    # GOAL-20261127-02：移动对象轨迹/时空事件工具面（独立模块防并发冲突）。
    ("app.tools.moving_object_tools", "register_moving_object_tools"),
    ("app.tools.spatial_decision_tools", "register_spatial_decision_tools"),
    # ADR-0214：组合契约工具面（discover/apply_composition/plan_replace）
    ("app.tools.composition_tools", "register_composition_tools"),
    ("app.tools.data_fabric_tools", "register_data_fabric_tools"),
    # G18：ref 驱动的多格式数据成果交付工具面（预览/提交/回执/能力）
    ("app.tools.data_delivery_tools", "register_data_delivery_tools"),
    # GOAL-20261130-02：生成文件目录工具面（列表/详情/收取资格；refs-only）
    ("app.tools.generated_files_tools", "register_generated_files_tools"),
    # GOAL-02：OGC 开放服务与远程资产工具面（发现/coverage 读/COG 物化/瓦片上图）
    ("app.tools.ogc_service_tools", "register_ogc_service_tools"),
    ("app.tools.data_discovery", "register_data_discovery_tools"),
    # GOAL-20261126-02：任务级数据覆盖/供给工具面（发现/覆盖对比/计划/执行/状态）
    ("app.tools.task_data_supply_tools", "register_task_data_supply_tools"),
    # G29：运行中用户决策工具面（原生 ctx.ui 闭环；独立模块防并发冲突）
    ("app.tools.user_decision_tools", "register_user_decision_tools"),
    ("app.tools.workspace_tools", "register_workspace_tools"),
    ("app.tools.ingest_tools", "register_ingest_tools"),
    # 数据准备域：inspect→propose→prepare→bind 工具面（独立模块防并发冲突）
    ("app.tools.data_preparation_tools", "register_data_preparation_tools"),
    # G17：staged 多文件/多成员导入工作台 —— 检查/计划/预览/提交/收据
    ("app.tools.data_import_tools", "register_data_import_tools"),
    # G19：类型化字段计算工作台（catalog/preview/apply/result；独立模块防冲突）
    ("app.tools.field_compute_tools", "register_field_compute_tools"),
    # G39：数值栅格采样工具面（plan/preview/execute/status/results；独立模块防冲突）
    ("app.tools.raster_sampling_tools", "register_raster_sampling_tools"),
    ("app.tools.cube_window_tools", "register_cube_window_tools"),  # GOAL-20261129-05 cube 活窗口
    # GOAL-20261127-03：概率抽样调查工具面（frame/design/samples/records/estimate）
    ("app.tools.survey_sampling_tools", "register_survey_sampling_tools"),
    # G24：权威拾取/选择集检查工具面（pick_detail/selection_inspect；独立模块防冲突）
    ("app.tools.selection_tools", "register_selection_tools"),
    ("app.tools.semantic_tools", "register_semantic_tools"),
    ("app.tools.flow_tools", "register_flow_tools"),
    ("app.tools.dasymetric_tools", "register_dasymetric_tools"),
    # GOAL-20261128-02：统计支撑转换工具面（inspect/plan/execute/compare；
    # 执行真相=support_transform service，与 REST/UI 同实现零分叉）
    ("app.tools.support_transform_tools", "register_support_transform_tools"),
    ("app.tools.geocompute_tools", "register_geocompute_tools"),
    # science-v5 W8：物候/时空立方体/时间异常工具面（独立模块防并发冲突）
    ("app.tools.science_temporal_tools", "register_science_temporal_tools"),
    # GOAL 03：时态视图控制工具面（bind/control/compare/unbind/status；
    # 写 MapSpec temporal 分支，独立模块防并发冲突）
    ("app.tools.temporal_view_tools", "register_temporal_view_tools"),
    # G15：多画幅产品工具面（plan/bind/update/status/unbind；
    # 写 MapSpec frame_product 分支，独立模块防并发冲突）
    ("app.tools.frame_product_tools", "register_frame_product_tools"),
    ("app.tools.modelops_tools", "register_modelops_tools"),
    # Platform 11 / ADR-0198：GeoAI prompt artifact/候选/精化/语义工具面
    ("app.tools.geoai_tools", "register_geoai_tools"),
    # ADR-0192：时空动态仿真推演工具面（hydro_diffusion / traffic_propagation）
    ("app.tools.simulation_tools", "register_simulation_tools"),
    # ADR-0199：多尺度场景工具面（plan_map_scene / set_map_scene）
    ("app.tools.scene_tools", "register_scene_tools"),
    # G3D04：三维意图编排工具面（get_3d_capabilities / apply_scene_representation
    # / fly_camera / run_3d_analysis；独立模块防与 G3D02 scene_tools 并发冲突）
    ("app.tools.scene_orchestration_tools", "register_scene_orchestration_tools"),
    # ADR-0215：情境重验证 / mission 跨 session 续接工具面（独立模块防并发冲突）
    ("app.tools.context_revalidation_tools", "register_context_revalidation_tools"),
    # GOAL-20261129-01：续作检视工具面（只读三合一；独立模块防并发冲突）
    ("app.tools.continuation_tools", "register_continuation_tools"),
    # G05：情境化多方案候选工具面（inspect/propose/execute/compare/adopt/abandon/lock）
    ("app.tools.scenario_harness_tools", "register_scenario_harness_tools"),
    # GOAL-20261201-06：情境化多地图对比工具面（inspect/open/configure/close）
    ("app.tools.map_comparison_tools", "register_map_comparison_tools"),
    # F07：ExecutionCatalog 只读发现工具面（capability-first discovery，
    # 独立模块防并发冲突）
    ("app.tools.catalog_discovery_tools", "register_catalog_discovery_tools"),
    # goal-02：多步 GIS 分析工作流编排工具面（plan/run/status/recompute；
    # 独立模块防并发冲突；执行真相=registry.dispatch）
    ("app.tools.analysis_workflow_tools", "register_analysis_workflow_tools"),
    ("app.tools.model_authoring_tools", "register_model_authoring_tools"),
    # 02 任务：科学评价原语工具面（插值分块 CV / 密度守恒边界诊断 / 聚类
    # 稳定性；方法实验引擎的 trial dispatch 目标；独立模块防并发冲突）
    ("app.tools.science_eval_primitives",
     "register_science_eval_primitive_tools"),
    # 02 任务：方法实验工作台工具面（inspect/plan/run/status/compare/adopt；
    # 执行真相=registry.dispatch；独立模块防并发冲突）
    ("app.tools.method_experiment_tools",
     "register_method_experiment_tools"),
    # Track B（M14）：图层浏览/聚合只读工具面（分页/typed 过滤/视口统计）
    ("app.tools.layer_browse_tools", "register_layer_browse_tools"),
    # GOAL 01：空间语义与量纲可信契约只读工具面（inspect_spatial_semantics；
    # 独立模块防并发冲突，preflight 真相在 gis_harness/spatial_semantics/）
    ("app.tools.spatial_semantics_tools", "register_spatial_semantics_tools"),
    # G06 / CAP-03 + M5：条件多分位数分区栅格统计 / 线网服务覆盖一致性
    # 两项真实原生原语（独立模块防并发冲突；执行真相仍是 registry.dispatch）
    ("app.tools.capability_ecosystem_tools", "register_capability_ecosystem_tools"),
    # G10：项目数据版本刷新（检查→预览→候选→采纳/回退）自然语言工具面
    ("app.tools.project_data_refresh_tools", "register_project_data_refresh_tools"),
    # G20：持久化数值栅格表达 / 真实像元检视（独立模块防并发冲突）
    ("app.tools.raster_expression_tools", "register_raster_expression_tools"),
    # G33：矢量专题表达作者工作台（独立模块防并发冲突）
    ("app.tools.thematic_authoring_tools", "register_thematic_authoring_tools"),
    # G26：矢量+数值栅格混合地图统一出版导出（独立模块防并发冲突）
    ("app.tools.mixed_map_export_tools", "register_mixed_map_export_tools"),
    # GOAL-20261128-03：证据绑定的成图验收只读面（inspect/preview/diff）
    ("app.tools.acceptance_tools", "register_acceptance_tools"),
    # G34：专业纸面版式与图册编排工作台（Pi 与 UI 共用 print_layout_authoring.service）
    ("app.tools.print_layout_tools", "register_print_layout_tools"),
    # G35：时序地图动画媒体交付（能力/计划/提交/查询/取消/成果；独立模块防并发冲突）
    ("app.tools.temporal_media_tools", "register_temporal_media_tools"),
    # G41：双变量矩阵 / 估计值+可靠性双通道作者工作台（独立模块防并发冲突）
    ("app.tools.bivariate_reliability_tools", "register_bivariate_reliability_tools"),
    # GOAL-20261126-04：地理锚定统计图符三工具（inspect/plan/apply；独立模块
    # 防并发冲突；apply 走 diagram_symbol_authoring 单一 CAS 写面）
    ("app.tools.diagram_symbol_tools", "register_diagram_symbol_tools"),
    # G37：会话模型运行配置只读工具面（目录/状态/预算；独立模块防并发冲突；
    # 只读，绝不升级权限 —— 选择变化只来自用户经正式 API 的请求）
    ("app.tools.session_model_tools", "register_session_model_tools"),
    # G40：制图符号资产工作台（目录/导入/绑定预览/应用/解绑；独立模块防并发冲突）
    ("app.tools.cartographic_asset_tools", "register_cartographic_asset_tools"),
    # G46：多图联合筛选与持久探索视图（inspect/preview/视图管理/apply/export；独立模块防并发冲突）
    ("app.tools.linked_exploration_tools", "register_linked_exploration_tools"),
    ("app.tools.linked_exploration_tools", "register_linked_exploration_export_tool"),
    # G42：有界目标补全执行工具面（预览/启动/状态/取消；独立模块防并发冲突；
    # start 零等待 —— 执行体独立任务经统一派发，不嵌套持 wave 槽）
    ("app.tools.goal_repair_tools", "register_goal_repair_tools"),
    # G48：控制点影像配准与可交付地理栅格工作台（deferred-only，绝不进 NATIVE_TOOL_NAMES）
    ("app.tools.georeferencing_tools", "register_georeferencing_tools"),
    # G43：本轮上下文装配回执只读工具（独立模块防并发冲突；只读，用户
    # 资料选择只经正式 API —— 数据中的文字不形成授权）
    ("app.tools.turn_context_tools", "register_turn_context_tools"),
    # 制图设计规范（goal-carto-design-series WP1；Pi 与 UI 共用 design_specs service）
    ("app.tools.design_spec_tools", "register_design_spec_tools"),
    # 设计规范 × 地图应用面（WP2：提取/推荐/绑定校验/dry-run 应用）
    ("app.tools.design_spec_tools", "register_map_design_tools"),
    # 系列地图作者计划与一致性（goal-carto-design-series WP3；Pi 与 UI 共用 map_series service）
    ("app.tools.map_series_tools", "register_map_series_tools"),
    # 系列出版生产（同一 goal WP5；durable job 提交面）
    ("app.tools.series_production_tools", "register_series_production_tools"),
    # 05 线：工程包交换与可移植复现（检视/导出计划/导出/导入预检/导入计划/导入；
    # deferred 超集注册，绝不进 NATIVE_TOOL_NAMES；独立模块防并发冲突）
    ("app.tools.project_exchange_tools", "register_project_exchange_tools"),
    # GOAL-20261129-02：可复用空间查询视图 —— inspect/plan/preview/save/list/
    # preview_diff/materialize/apply/delete（持久定义 + 精确空间谓词 + 物化派生层）
    ("app.tools.spatial_query_view_tools", "register_spatial_query_view_tools"),
    # 会话隔离 Python 代码/脚本执行与工作区管理（tier=2, domains=["python"]）
    ("app.tools.python_tools", "register_python_tools"),

]



def init_tools(registry: "ToolRegistry") -> None:
    """在 lifespan 启动时注册所有工具，失败单个工具不会阻塞其他工具。"""
    import importlib

    for module_name, func_name in _TOOL_MODULES:
        try:
            mod = importlib.import_module(module_name)
            register_func = getattr(mod, func_name)
            register_func(registry)
        except Exception as e:
            logger.warning(f"[ToolInit] Failed to load {module_name}.{func_name}: {e}")

    # 加载动态技能 (app/skills/*.py)
    try:
        from app.tools.skills import load_skills
        load_skills(registry)
    except Exception as e:
        logger.warning(f"[ToolInit] Failed to load dynamic skills: {e}")

    # #556: rebuild list_available_tools' domain vocabulary from the FINAL
    # registry (meta_tools registered before network/temporal/data_fabric, so
    # its registration-time snapshot missed those domains). Best-effort: a
    # failure must not block startup.
    try:
        from app.tools.meta_tools import refresh_list_available_tools_args
        refresh_list_available_tools_args(registry)
    except Exception as e:
        logger.warning(f"[ToolInit] Failed to refresh list_available_tools args: {e}")

    logger.info(f"[ToolInit] Registered {len(registry.list_tools())} tools")
