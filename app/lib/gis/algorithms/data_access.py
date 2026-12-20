"""数据获取 域算法包（ADR-0099 §34 domain packs）。

描述符逐字迁自 algorithm_registry._SEED_ALGORITHMS（2026-09 split）；
中央 registry 只聚合与校验 —— 本模块是 data_access 域的唯一事实源，
新算法在各自的域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.algorithm_registry import (
    AlgorithmDescriptor,
    BackendVariant,
    NumericalTolerance,
    ResourceEnvelope,
)

ALGORITHMS: List[AlgorithmDescriptor] = [

    AlgorithmDescriptor(
        # science_v4 契约 ratchet：heavy（memory_cost=high）必须三声明。
        resource_envelope=ResourceEnvelope(
            bytes_per_feature=96.0,
            notes="有界 JSON 统计/facet 条件求交（max_features_hint=250k 为提示非硬闸）",
        ),
        cancellation_profile="none",
        tolerance=NumericalTolerance(rtol=1e-9, atol=1e-9, policy="conformance"),
        id="data.linked_exploration.preview",
        name="联动探索冻结源条件预览",
        capabilities=["linked_exploration"],
        category="data_access",
        input_artifact_types=["feature_collection"],
        # The preview returns bounded JSON statistics, not a persisted table artifact.
        tool_candidates=["webgis_exploration_preview"],
        # heavy（memory_cost=high）的规模窗口：窗口取实现里的活守卫 ——
        # 冻结源 250k 硬帽 + STATS_SCAN_LIMIT / METRIC_SCAN_LIMIT（每次扫描
        # 先拒绝后物化，超限 typed 422）。
        backend_variants=[
            BackendVariant(
                id="pure_python_bounded_scan", backend="pure_python",
                tool="webgis_exploration_preview",
                min_features=1, max_features=250_000,
                notes="纯 Python 单遍扫描；单源要素 ≤250k（冻结硬帽 + 统计/指标扫描帽，超限 typed 拒绝）",
            ),
        ],
        runtime_status="native",
        crs_class="CRS_AGNOSTIC",
        preferred_execution_policy="ASYNC",
        deterministic=True,
        max_features_hint=250_000,
        cpu_cost="medium",
        memory_cost="high",
        io_cost="medium",
        assumptions=[
            "同一冻结源（ref/revision/fingerprint）；ChartSpec 与 typed conditions 校验通过",
            "类别/范围条件按 AND 求交；facet 排除本图条件，full 应用全部条件",
        ],
        limitations=[
            "只返回有界 JSON 统计、源锚点与可选 selection handle，不生成持久 stats_table 产物",
            "不替代探索视图创建、应用、表格分页或导出工具；范围图仅支持 count",
        ],
        conformance_tests=[
            "tests/unit/gis/test_registry_residuals_2123.py::test_linked_exploration_preview_tool_uses_real_contract",
            "tests/integration/test_g46_service_journey.py::TestInspectAndPreview::test_combined_intersection_e02",
        ],
    ),
        AlgorithmDescriptor(
            id="poi.query.local", name="POI 查询（本地优先）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_query_local_poi_db_missing_typed_contract",
                "tests/unit/gis/test_algo_conformance_v2.py::test_query_local_poi_polygon_format_typed_contract",
            ],
            capabilities=["poi_query"],
            input_artifact_types=[],
            output_artifact_type="poi_feature_set",
            geometry_requirements=[],
            tool_candidates=["query_local_poi", "search_poi", "query_osm_poi"],
            cpu_cost="low", memory_cost="low", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["本地数据优先（本地索引），不做几何改写"],
            limitations=["查询结果依赖本地数据完整性（元数据披露来源）"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
                    priority=10,
        ),

        AlgorithmDescriptor(
            id="admin.boundary.local", name="行政区边界获取（本地 SHP）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_admin_boundary_local_level_and_identifier_contract",
            ],
            capabilities=["admin_boundary_query"],
            output_artifact_type="admin_boundary_set",
            geometry_requirements=["polygon"],
            tool_candidates=["get_local_admin_boundary"],
            cpu_cost="low", memory_cost="low", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["本地 SHP 边界面获取（不做几何改写）"],
            limitations=["边界现势性依赖本地数据版本（来源披露）"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
                    priority=10,
        ),

        AlgorithmDescriptor(
            id="public.observation.materialize", name="公开观测点数据物化（GBIF / Open-Meteo）",
            category="data_access",
            capabilities=["dataset_materialization"],
            input_artifact_types=[],
            output_artifact_type="point_feature_set",
            geometry_requirements=["point"],
            # dataset_materialization 声明面的三个物化工具（capability 描述符
            # 自述的 provider 面）：远程查询/COG 资产/OGC Coverage 的显式预算
            # 窗口读取与本地 ref 物化。补链让「声明 ↔ 算法派生面」一致，
            # 消除疑似误声明（governance hint：修声明或为该工具注册算法链）。
            tool_candidates=[
                "gbif_occurrences", "weather_current_points",
                "materialize_dataset", "materialize_remote_raster_asset",
                "read_coverage_subset",
            ],
            cpu_cost="low", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=[
                "真实公开 API 由后端代理拉取，响应落会话 ref；不伪造观测点",
                "GBIF 限量样本与 Open-Meteo 站点参数均随请求披露",
            ],
            limitations=[
                "外部可用性 / 配额 / 传输错误不可控；last-good 复用必须披露，不能冒充新响应",
                "GBIF 样本不是全量；气象站点缺字段时跳过并计数",
            ],
            crs_class="GEOGRAPHIC_OK",
            random_seed_policy="unseeded",
            deterministic=False,
            scientific_status="EXPERIMENTAL",
            conformance_tests=[
                "tests/unit/test_biodiversity_tools.py::test_gbif_results_to_fc_drops_rows_without_coordinates",
                "tests/unit/test_weather_tools.py::test_station_feature_wind_from_direction_becomes_to_bearing",
            ],
            priority=10,
        ),

        AlgorithmDescriptor(
            id="raster.source.weather_radar", name="公开气象雷达栅格获取",
            category="data_access",
            capabilities=["raster_source"],
            input_artifact_types=[],
            output_artifact_type="raster_surface",
            geometry_requirements=["raster"],
            tool_candidates=["weather_radar_overlay"],
            cpu_cost="low", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=[
                "RainViewer 帧元数据与瓦片由后端拉取并拼成透明 PNG，官方 dBZ 色表",
                "同帧同范围复用会话缓存；瓦片数有硬上限",
            ],
            limitations=[
                "雷达帧有观测延迟；瓦片可用性与第三方字体 / CDN 故障不影响数据真实性披露",
                "超预算时自动降低 zoom，不拆成大量重复叠加层",
            ],
            crs_class="RASTER_GRID",
            random_seed_policy="unseeded",
            deterministic=False,
            scientific_status="EXPERIMENTAL",
            compatible_map_models=["raster_surface"],
            conformance_tests=[
                "tests/unit/test_weather_tools.py::test_tile_grid_picks_largest_zoom_within_tile_budget",
                "tests/unit/test_weather_tools.py::test_pick_frame_by_offset",
            ],
            priority=10,
        ),

        AlgorithmDescriptor(
            id="raster.source.dem", name="DEM 栅格获取",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_fetch_dem_bbox_typed",
                "tests/unit/gis/test_algo_conformance_v2.py::test_fetch_dem_item_mapping_oracle",
            ],
            capabilities=["raster_source"],
            output_artifact_type="terrain_surface",
            geometry_requirements=["raster"],
            tool_candidates=["fetch_dem"],
            cpu_cost="low", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["DEM 拉取（Copernicus 30m）经 STAC/非交互通道"],
            limitations=["在线数据源：可用性与产品版本不受本库控制（external）"],
            crs_class="RASTER_GRID",
            random_seed_policy="deterministic",
            scientific_status="EXPERIMENTAL",
            compatible_map_models=["raster_surface"],
            priority=10,
        ),

        AlgorithmDescriptor(
            id="admin.boundary_lookup", name="行政区边界获取", category="data_access",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_admin_boundary_lookup_local_first_hit",
                "tests/unit/gis/test_algo_conformance_v2.py::test_admin_boundary_lookup_typed_token_error_when_unconfigured",
            ],
            deterministic=False,
            capabilities=["admin_boundary_query"],
            output_artifact_type="polygon_feature_set",
            tool_candidates=["get_admin_division"],
            cpu_cost="low", memory_cost="low", io_cost="medium",
            preferred_execution_policy="THREAD", priority=10,
            algorithm_family="data_access",
            assumptions=["行政区边界检索（本地优先，在线兜底）"],
            limitations=["在线兜底结果可变（deterministic=False 已声明）"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="unseeded",
            scientific_status="EXPERIMENTAL",
        ),

        AlgorithmDescriptor(
            id="poi.area_search", name="区域 POI 检索", category="data_access",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_poi_around_typed_geometry_contract",
                "tests/unit/gis/test_algo_conformance_v2.py::test_poi_polygon_extraction_typed_contract",
            ],
            deterministic=False,
            capabilities=["poi_query"],
            output_artifact_type="poi_feature_set",
            tool_candidates=["search_poi_around", "search_poi_polygon"],
            cpu_cost="low", memory_cost="low", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=20,
            algorithm_family="data_access",
            assumptions=["范围检索（在线 POI 服务）——external API 客户端",
                         "结果内容/排序由服务方决定（本库不重排）"],
            limitations=["deterministic=False：在线结果可变（已声明）",
                         "服务配额/风控可能拒绝（结构化错误返回）"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="unseeded",
            scientific_status="EXPERIMENTAL",
        ),

        # ── 数据控制平面（Data Control Plane V4 / GeoCompute V5）──────────

        AlgorithmDescriptor(
            id="data.ingest.pipeline", name="会话数据摄入管线",
            backend_variants=[
                BackendVariant(
                    id="pure_python_inline", backend="pure_python", deterministic=True,
                    min_features=1, max_features=50000,
                    notes="内联工具路径 ≤8MB 载荷（_MAX_PAYLOAD_BYTES，约数万要素，保守取 5 万）；更大走 /upload 文件通道"),
            ],
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_ingest_pipeline_fingerprint_dedup_and_bounded_profile",
                "tests/unit/gis/test_algo_conformance_v2.py::test_ingest_pipeline_tool_typed_payload_rejection",
            ],
            capabilities=["dataset_ingest"],
            output_artifact_type="feature_collection",
            tool_candidates=["ingest_dataset"],
            cpu_cost="medium", memory_cost="high", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["内容指纹去重可重复触发（同载荷幂等返回既有 ref）"],
            limitations=["内联载荷 ≤8MB；更大文件走 POST /upload 通道"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            priority=10,
        ),

        AlgorithmDescriptor(
            id="coordinate.operations.reproject", name="可审阅坐标操作派生重投影",
            conformance_tests=[
                "tests/coordinate_operations/test_kernel_and_candidates.py",
                "tests/coordinate_operations/test_execute_flow.py",
            ],
            capabilities=["coordinate_operations"],
            output_artifact_type="feature_collection",
            tool_candidates=["webgis_coordop_execute"],
            cpu_cost="medium", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["源 CRS 由载体权威元数据确认；操作/环境在计划中冻结"],
            limitations=["静态 2D 核心（Z 仅原值保留）；无格网环境高精度操作不可执行"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            priority=10,
        ),

        AlgorithmDescriptor(
            id="data.join.authoring", name="两源数据关联与空间富集",
            conformance_tests=[
                "tests/unit/data_join_authoring/test_executor_attribute.py",
                "tests/unit/data_join_authoring/test_executor_spatial.py",
                "tests/unit/data_join_authoring/test_service_flows.py",
            ],
            capabilities=["data_join_authoring"],
            output_artifact_type="stats_table",
            tool_candidates=["webgis_data_join_execute"],
            cpu_cost="medium", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["两源在行/对/输出预算内；键/空间谓词与基数政策显式声明"],
            limitations=["本版仅属性键 + 点×面；null/missing 双侧永不匹配"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            priority=10,
        ),

        AlgorithmDescriptor(
            id="data.federated.chain", name="多源链式联邦查询",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_federated_chain_two_source_attribute_join_oracle",
                "tests/unit/gis/test_algo_conformance_v2.py::test_federated_chain_typed_errors",
            ],
            capabilities=["federated_dataset_query"],
            output_artifact_type="stats_table",
            tool_candidates=["query_federated_chain"],
            cpu_cost="medium", memory_cost="medium", io_cost="high",
            preferred_execution_policy="CELERY",
            algorithm_family="data_access",
            assumptions=["左深链计划；半连接右表约减在预算内"],
            limitations=["逐跳预算 fail-fast；绝不拉全量大表"],
            crs_class="PROJECTED_REQUIRED",
            random_seed_policy="deterministic",
            priority=10,
        ),

        AlgorithmDescriptor(
            id="workspace.snapshot.durable", name="工作空间快照（保存/恢复）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_workspace_snapshot_durable_roundtrip",
            ],
            capabilities=["workspace_snapshot"],
            tool_candidates=["save_workspace_snapshot", "restore_workspace_snapshot"],
            cpu_cost="low", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="data_access",
            assumptions=["快照元数据始终落盘；materialize=claimed 时载荷物化到持久内容库"],
            limitations=["materialize=none 的快照在会话过期后仅元数据可读"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            priority=10,
        ),

        AlgorithmDescriptor(
            id="workspace.inspection.readonly", name="工作空间状态检视（只读）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_workspace_inspection_readonly_contract",
            ],
            capabilities=["workspace_state_inspection"],
            # 真实只读检视面：产物账本（describe_artifact/find_artifacts_by_role/
            # get_lineage/list_analysis_assets）、数据集目录（list_datasets/
            # search_datasets）、上传与导入状态（list_uploaded_data/get_upload_info/
            # import_batch_*）、图层引用（inventory_layers）与计算作业状态
            # （field_compute_status）——逐 handler 核实 side_effect=pure。
            tool_candidates=["describe_workspace", "list_workspace_snapshots",
                             "describe_artifact", "find_artifacts_by_role",
                             "get_lineage", "list_analysis_assets",
                             "list_datasets", "search_datasets",
                             "list_uploaded_data", "get_upload_info",
                             "import_batch_inspect", "import_batch_receipt",
                             "import_commit_status", "inventory_layers",
                             "field_compute_status"],
            cpu_cost="low", memory_cost="low", io_cost="low",
            preferred_execution_policy="LOCAL",
            algorithm_family="data_access",
            assumptions=["只读投影，绝不改工作空间状态"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            priority=10,
        ),
        AlgorithmDescriptor(
            id="data.prepare", priority=10, name="数据集准备", category="data_access",
            capabilities=["data_preparation"], tool_candidates=["prepare_dataset"],
            deterministic=False, preferred_execution_policy="ASYNC",
            crs_class="CRS_AGNOSTIC", algorithm_family="data_access",
            random_seed_policy="none",
            assumptions=["输入为会话内 source_ref；准备计划保留原始数据并产新引用"],
            limitations=["需确认的字段/坐标歧义以 requires_input 或 blocked 返回"],
            conformance_tests=["tests/unit/gis/test_native_surface_bindings.py::test_native_surface_binding_contract",
                "tests/unit/test_data_preparation_tools_v1.py::TestDispatchRealChain::test_prepared_state_full_auto"],
        ),
        AlgorithmDescriptor(
            id="layer.features.page", priority=10, name="图层要素分页", category="data_access",
            capabilities=["layer_browse"], tool_candidates=["webgis_layer_features_page"],
            deterministic=True, preferred_execution_policy="ASYNC",
            crs_class="CRS_AGNOSTIC", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["有界分页、字段投影和 typed 过滤，不下载整包"],
            limitations=["返回 total_matching/is_complete/truncated，未知总数不得当全量"],
            conformance_tests=["tests/unit/gis/test_native_surface_bindings.py::test_native_surface_binding_contract",
                "tests/unit/test_layer_browse_tools.py::test_features_page_honest_metadata"],
        ),
        AlgorithmDescriptor(
            id="layer.aggregate", priority=20, name="图层窗口聚合", category="data_access",
            capabilities=["layer_browse"], tool_candidates=["webgis_layer_aggregate"],
            deterministic=True, preferred_execution_policy="ASYNC",
            crs_class="CRS_AGNOSTIC", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["全扫过滤窗口的分组统计，原始数据只读"],
            limitations=["分组溢出和非数值计数显式披露，不补造分母"],
            conformance_tests=["tests/unit/gis/test_native_surface_bindings.py::test_native_surface_binding_contract",
                "tests/unit/test_layer_browse_tools.py::test_aggregate_window_stats"],
        ),
        AlgorithmDescriptor(
            id="layer.feature.detail", priority=30, name="单要素详情", category="data_access",
            capabilities=["layer_browse"], tool_candidates=["webgis_layer_feature_detail"],
            deterministic=True, preferred_execution_policy="ASYNC",
            crs_class="CRS_AGNOSTIC", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["按稳定 id 获取单要素，原始数据只读"],
            limitations=["positional id 仅对当前数据版本稳定"],
            conformance_tests=["tests/unit/gis/test_native_surface_bindings.py::test_native_surface_binding_contract",
                "tests/unit/test_layer_browse_tools.py::test_feature_detail_native_and_positional_namespaces"],
        ),
        # ── GOAL-20261129-02：可复用空间查询视图 ────────────────────────
        AlgorithmDescriptor(
            id="spatial_query_view.query", priority=40, name="空间查询视图定义与预览",
            category="data_access",
            capabilities=["spatial_query_views"],
            tool_candidates=["webgis_query_view_inspect", "webgis_query_view_plan",
                             "webgis_query_view_preview", "webgis_query_view_views",
                             "webgis_query_view_preview_diff"],
            deterministic=True, preferred_execution_policy="ASYNC",
            crs_class="GEOGRAPHIC_OK", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["属性谓词复用 feature_pages 闭词表 AST；空间谓词为"
                         "精确子集（within/intersects/touches/distance_within）",
                         "bbox 仅预筛（保守超集披露）；distance 在显式 UTM 投影"
                         "平面取米"],
            limitations=["total_matching 仅在可证时非 null；无效几何单列"
                         "invalid_geometry 绝不静默；反经线按平面语义（编译面披露）"],
            conformance_tests=["tests/unit/test_spatial_query_views_contract.py",
                "tests/unit/test_spatial_query_views_execute.py"],
        ),
        AlgorithmDescriptor(
            id="spatial_query_view.persist", priority=50, name="空间查询视图持久化与物化",
            category="data_access",
            capabilities=["spatial_query_views"],
            tool_candidates=["webgis_query_view_save", "webgis_query_view_delete",
                             "webgis_query_view_materialize",
                             "webgis_query_view_apply"],
            deterministic=True, preferred_execution_policy="ASYNC",
            crs_class="LOCAL_METRIC_REQUIRED", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["命名视图持久化（revision CAS + 源锚）；物化 = 新派生"
                         " ref（源永不改写，同定义+参数+源版本幂等）；上图走"
                         " MapSpec CAS"],
            limitations=["源前进 → typed stale 显式确认（confirm_stale）才切换；"
                         "未确认预览绝不落层"],
            conformance_tests=["tests/integration/test_sqv_service_journey.py"],
        ),
        AlgorithmDescriptor(
            id="spatial.semantics.inspect", priority=10, name="空间语义契约检视", category="data_access",
            capabilities=["spatial_semantics"], tool_candidates=["inspect_spatial_semantics"],
            deterministic=True, preferred_execution_policy="LOCAL",
            crs_class="CRS_AGNOSTIC", algorithm_family="data_access",
            random_seed_policy="deterministic",
            assumptions=["检视 CRS 来源、轴序与计算空间，不改写数据"],
            limitations=["未知 CRS 如实报告 unknown，不猜测坐标系"],
            conformance_tests=["tests/unit/gis/test_native_surface_bindings.py::test_native_surface_binding_contract",
                "tests/unit/gis_harness/spatial_semantics/test_tool_adapters.py::test_inspect_spatial_semantics_tool_discoverable"],
        ),
    ]
