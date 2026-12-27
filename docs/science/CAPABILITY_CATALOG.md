# 能力目录（自动生成 · ADR-0181）

> **本文件由能力图派生，请勿手工编辑。** 事实源：
> `app/lib/gis/capability_registry.py`（capability 词表）、
> `app/services/gis_harness/capability_graph.py`（派生图 + 结构审计）、
> recipes / product_templates / component_registry / data_fabric
> （provider 四段）。再生成：`python scripts/gen_capability_catalog.py`。
> 治理语义：本目录披露 warning 级结构发现（孤儿 / 环 / 不可达 /
> 无消费者 / 弃用暴露）——「先可观测，再逐段收紧」；error 级闸仍在
> `registry_validation.validate_gis_library`（零容忍）。
> 确定性口径：目录投影**运行时合并图**（含 modelops 本地注册模型）——
> 本机存在本地注册模型时重生成的字节可能与入库版不同，以 CI（空
> modelops 注册面）为入库真相；staleness 闸按输入指纹判定，不受此影响。

## 总览

- capability 词表：238 条（图内 238 节点）
- 图节点 1466 / 边 3730 / graph fingerprint `dbfa654a020121f4`
- provider 面：algorithm 276，component 25，model 0，provider(adapters) 18，template 8，tool 711，workflow(recipes) 166
- 域分布：`cartography` 6，`data_access` 4，`general` 106，`geometry` 3，`modelops` 1，`network` 17，`platform` 35，`raster` 61，`statistics` 2，`temporal` 3

## Capability 词表

| id | domain | category | status | offline | deterministic | fallbacks | incompatible |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `accessibility` | network | network | native | — | yes | — | — |
| `admin_aggregation` | general | analysis | native | — | yes | — | — |
| `admin_boundary_query` | general | data_access | native | — | yes | — | — |
| `analysis_diagnostics` | statistics | analysis | planned | — | no | — | — |
| `analytical_density` | general | density | native | — | no | — | — |
| `areal_interpolation` | general | analysis | native | — | yes | — | — |
| `band_math` | raster | raster | native | — | yes | — | — |
| `band_statistics` | raster | raster | native | — | yes | — | — |
| `bivariate_local_moran` | general | statistics | native | — | yes | — | — |
| `bivariate_morans_i` | general | statistics | native | — | yes | — | — |
| `block_kriging` | general | analysis | native | — | yes | — | — |
| `cartography_acceptance_qa` | platform | platform | planned | — | no | — | — |
| `cartography_paper_scale_apply` | platform | platform | planned | — | yes | — | — |
| `cartography_paper_scale_inspect` | platform | platform | planned | — | yes | — | — |
| `cartography_paper_scale_preview` | platform | platform | planned | — | yes | — | — |
| `cartography_scale_apply` | cartography | presentation | native | — | no | — | — |
| `cartography_scale_inspect` | cartography | presentation | native | — | yes | — | — |
| `cartography_scale_portrayal_apply` | platform | platform | planned | — | yes | — | — |
| `cartography_scale_portrayal_inspect` | platform | platform | planned | — | yes | — | — |
| `cartography_scale_preview` | cartography | presentation | native | — | yes | — | — |
| `category_breakdown` | general | statistics | native | — | yes | — | — |
| `change_detection` | general | analysis | native | — | yes | — | — |
| `closest_facility` | network | network | native | — | yes | — | — |
| `cloud_qc_advisory` | raster | raster | native | — | yes | — | — |
| `cokriging` | general | analysis | native | — | yes | — | — |
| `convex_hull` | general | analysis | native | — | yes | — | — |
| `coordinate_operations` | general | data_access | native | — | yes | — | — |
| `cost_distance_analysis` | raster | raster | native | — | yes | — | — |
| `cross_k_function` | general | density | native | — | yes | — | — |
| `cross_pair_correlation` | general | density | native | — | yes | — | — |
| `crs_transformation` | platform | platform | planned | — | yes | — | — |
| `data_delivery` | data_access | data_access | planned | — | no | — | — |
| `data_fusion_authoring` | general | data_access | planned | — | yes | — | — |
| `data_join_authoring` | general | data_access | native | — | yes | — | — |
| `data_preparation` | general | data_access | native | — | no | — | — |
| `data_source_pipeline` | platform | platform | planned | — | yes | — | — |
| `dataset_ingest` | general | data_access | native | — | yes | — | — |
| `dataset_ingestion` | general | platform | planned | — | yes | — | — |
| `dataset_materialization` | data_access | data_access | planned | — | no | — | — |
| `dataset_preparation` | general | platform | planned | — | yes | — | — |
| `dataset_profiling_quality` | platform | platform | planned | — | yes | — | — |
| `density_surface` | general | density | native | — | no | grid_binning | — |
| `directional_distribution_analysis` | platform | platform | planned | — | yes | — | — |
| `emerging_hotspot_analysis` | general | statistics | native | — | yes | — | — |
| `endmember_extraction` | raster | raster | native | — | yes | — | — |
| `evidence_map_brief` | platform | platform | planned | — | yes | — | — |
| `external_route_planning` | network | network | native | — | no | — | — |
| `federated_dataset_query` | general | data_access | native | — | yes | — | — |
| `field_compute` | general | platform | planned | — | yes | — | — |
| `field_contract_authoring` | data_access | data_access | planned | — | no | — | — |
| `frame_product_bind` | general | platform | planned | — | yes | — | — |
| `frame_product_plan` | general | platform | planned | — | yes | — | — |
| `frame_product_status` | general | platform | planned | — | yes | — | — |
| `frame_product_unbind` | general | platform | planned | — | yes | — | — |
| `frame_product_update` | general | platform | planned | — | yes | — | — |
| `general_g` | general | statistics | native | — | yes | — | — |
| `generated_files_registry` | data_access | data_access | planned | — | no | — | — |
| `geocoding` | platform | platform | planned | — | no | — | — |
| `geographical_detector` | general | statistics | native | — | yes | — | — |
| `geometry_buffer` | general | analysis | native | — | yes | — | — |
| `geometry_centroid` | general | analysis | native | — | yes | — | — |
| `geometry_clip` | general | analysis | native | — | yes | — | — |
| `geometry_dissolve` | general | analysis | native | — | yes | — | — |
| `geometry_overlay` | general | analysis | native | — | yes | — | — |
| `georeferencing` | raster | analysis | planned | — | no | — | — |
| `geostatistical_simulation` | general | analysis | native | — | yes | — | — |
| `getis_ord_gi_star` | general | statistics | native | — | yes | — | — |
| `gis_context_revalidation` | platform | platform | planned | — | yes | — | — |
| `gis_map_comparison` | platform | platform | planned | — | yes | — | — |
| `gis_scenario_harness` | platform | platform | planned | — | yes | — | — |
| `global_gearys_c` | general | statistics | native | — | yes | — | — |
| `global_morans_i` | general | statistics | native | — | yes | — | — |
| `gravity_accessibility` | network | network | native | — | yes | — | — |
| `grid_binning` | general | density | native | — | yes | density_surface | — |
| `gwr` | general | statistics | native | — | yes | — | — |
| `habitat_suitability` | general | analysis | native | — | yes | — | — |
| `hotspot` | general | statistics | native | — | yes | — | — |
| `ica_transform` | raster | raster | native | — | yes | — | — |
| `image_segmentation` | raster | raster | native | — | yes | — | — |
| `indicator_kriging` | general | analysis | native | — | yes | — | — |
| `interpolation_model_selection` | general | analysis | native | — | yes | — | — |
| `join_count_statistics` | general | statistics | native | — | yes | — | — |
| `kde_density` | general | density | native | — | no | — | — |
| `landscape_metrics` | raster | raster | native | — | yes | — | — |
| `layer_browse` | general | data_access | native | — | yes | — | — |
| `layer_display_control` | platform | platform | planned | — | yes | — | — |
| `least_cost_path_analysis` | raster | raster | native | — | yes | — | — |
| `linked_exploration` | general | data_access | native | — | yes | — | — |
| `local_data_query` | platform | platform | planned | — | yes | — | — |
| `local_gearys_c` | general | statistics | native | — | yes | — | — |
| `local_join_count` | general | statistics | native | — | yes | — | — |
| `local_morans_i` | general | statistics | native | — | yes | — | — |
| `location_allocation` | network | network | native | — | yes | — | — |
| `mantel_test` | general | density | native | — | yes | — | — |
| `map_annotation_measurement` | platform | platform | planned | — | yes | — | — |
| `map_design` | platform | platform | planned | — | yes | — | — |
| `map_export_publishing` | platform | platform | planned | — | yes | — | — |
| `map_label_authoring` | general | platform | planned | — | yes | — | — |
| `map_print_layout` | platform | platform | planned | — | no | — | — |
| `map_selection_introspection` | platform | platform | planned | — | no | — | — |
| `map_series_authoring` | platform | platform | planned | — | no | — | — |
| `map_symbol_library` | platform | platform | planned | — | no | — | — |
| `map_viewport_control` | platform | platform | planned | — | yes | — | — |
| `mcda_evaluation` | general | analysis | native | — | yes | — | — |
| `meta_tool_surface` | platform | platform | planned | — | no | — | — |
| `mixed_map_export` | platform | platform | planned | — | no | — | — |
| `mnf_transform` | raster | raster | native | — | yes | — | — |
| `model_change_detection` | raster | analysis | native | — | yes | — | — |
| `model_embedding` | raster | analysis | native | — | yes | — | — |
| `model_image_segmentation` | raster | analysis | native | — | yes | — | — |
| `model_instance_segmentation` | raster | analysis | native | — | yes | — | — |
| `model_object_detection` | raster | analysis | native | — | yes | — | — |
| `model_promptable_segmentation` | raster | analysis | native | — | yes | — | — |
| `model_super_resolution` | raster | analysis | native | — | yes | — | — |
| `model_temporal_classification` | temporal | analysis | native | — | yes | — | — |
| `model_temporal_forecast` | temporal | analysis | native | — | yes | — | — |
| `modelops_governance` | modelops | platform | planned | — | no | — | — |
| `multi_ring_buffer` | general | analysis | native | — | yes | — | — |
| `ndvi` | raster | raster | native | — | yes | — | — |
| `nearest_neighbor_functions` | general | density | native | — | yes | — | — |
| `network_centrality` | network | network | native | — | yes | — | — |
| `od_flow_mapping` | network | network | native | — | yes | — | — |
| `od_matrix` | network | network | native | — | yes | — | — |
| `pair_correlation_function` | general | density | native | — | yes | — | — |
| `plan_workflow_orchestration` | platform | platform | planned | — | yes | — | — |
| `poi_query` | general | data_access | native | — | yes | — | — |
| `point_pattern_analysis` | general | density | native | — | yes | — | — |
| `point_profile` | general | statistics | native | — | yes | — | — |
| `project_exchange` | platform | platform | planned | — | no | — | — |
| `project_source_version_inventory` | general | platform | planned | — | yes | — | — |
| `proximity_buffer` | general | analysis | native | — | yes | — | — |
| `python_code_execution` | platform | platform | planned | — | no | — | — |
| `radiometric_normalization` | raster | raster | native | — | yes | — | — |
| `raster_change_detection` | raster | raster | native | — | yes | — | — |
| `raster_cog_conversion` | raster | raster | native | — | yes | — | — |
| `raster_dimensionality_reduction` | raster | raster | native | — | yes | — | — |
| `raster_display_expression` | raster | analysis | planned | — | no | — | — |
| `raster_reclassify` | raster | raster | native | — | yes | — | — |
| `raster_resample` | raster | raster | native | — | yes | — | — |
| `raster_sampling_workbench` | raster | analysis | planned | — | no | — | — |
| `raster_source` | raster | raster | native | — | yes | — | — |
| `rate_aggregation` | general | analysis | native | — | yes | — | — |
| `rate_smoothing` | general | statistics | native | — | yes | — | — |
| `refresh_atomic_adoption` | general | platform | planned | — | yes | — | — |
| `refresh_candidate_discard` | general | platform | planned | — | yes | — | — |
| `refresh_candidate_execution` | general | platform | planned | — | yes | — | — |
| `refresh_impact_explanation` | general | platform | planned | — | yes | — | — |
| `refresh_impact_preview` | general | platform | planned | — | yes | — | — |
| `refresh_status_query` | general | platform | planned | — | yes | — | — |
| `refresh_version_rollback` | general | platform | planned | — | yes | — | — |
| `region_events` | general | analysis | native | — | yes | — | — |
| `regression_kriging` | general | analysis | native | — | yes | — | — |
| `report_charting` | platform | platform | planned | — | yes | — | — |
| `route_optimization` | network | network | native | — | yes | — | — |
| `rs_cube_alignment` | raster | raster | native | — | yes | — | — |
| `rs_cube_describe` | raster | raster | native | — | yes | — | — |
| `rs_cube_window` | raster | analysis | planned | — | no | — | — |
| `rs_joint_fusion` | raster | raster | native | — | yes | — | — |
| `rs_sample_split` | raster | raster | native | — | yes | — | — |
| `rs_temporal_feature_pack` | raster | raster | native | — | yes | — | — |
| `rx_anomaly_detection` | raster | raster | native | — | yes | — | — |
| `sar_analysis` | raster | raster | native | — | yes | — | — |
| `sar_coherence` | raster | raster | native | — | yes | — | — |
| `sar_radiometric_calibration` | raster | raster | native | — | yes | — | — |
| `sar_speckle_filtering` | raster | raster | native | — | yes | — | — |
| `sar_terrain_geometry_correction` | raster | raster | native | — | yes | — | — |
| `sar_texture` | raster | raster | native | — | yes | — | — |
| `scenario_simulation` | platform | platform | planned | — | no | — | — |
| `scene_camera_action` | cartography | presentation | planned | — | yes | — | — |
| `scene_representation` | cartography | presentation | planned | — | yes | — | — |
| `service_area` | network | network | native | — | yes | — | — |
| `session_governance` | platform | platform | planned | — | no | — | — |
| `shortest_path` | network | network | native | — | yes | — | — |
| `space_time_interaction` | general | density | native | — | yes | — | — |
| `space_time_k_function` | general | density | native | — | yes | — | — |
| `spatial_clustering` | general | statistics | native | — | yes | — | — |
| `spatial_interaction` | network | network | native | — | yes | — | — |
| `spatial_interpolation` | general | analysis | native | — | yes | — | — |
| `spatial_join` | general | analysis | native | — | yes | — | — |
| `spatial_query_views` | general | data_access | native | — | yes | — | — |
| `spatial_regression` | general | statistics | native | — | yes | — | — |
| `spatial_sampling` | general | analysis | native | — | yes | — | — |
| `spatial_semantics` | general | data_access | native | — | yes | — | — |
| `spatial_weights_diagnostics` | general | statistics | native | — | yes | — | — |
| `spatiotemporal_clustering` | general | statistics | native | — | yes | — | — |
| `spatiotemporal_interpolation` | general | analysis | native | — | yes | — | — |
| `spectral_index` | raster | raster | native | — | yes | — | — |
| `spectral_target_detection` | raster | raster | native | — | yes | — | — |
| `spectral_unmixing` | raster | raster | native | — | yes | — | — |
| `survey_sampling` | general | analysis | native | — | yes | — | — |
| `tasseled_cap_transformation` | raster | raster | native | — | yes | — | — |
| `temporal_accessibility` | network | network | native | — | yes | — | — |
| `temporal_aggregate` | general | statistics | native | — | yes | — | — |
| `temporal_bind` | general | platform | planned | — | yes | — | — |
| `temporal_change_point` | general | analysis | native | — | yes | — | — |
| `temporal_compare` | general | platform | planned | — | yes | — | — |
| `temporal_composite` | raster | raster | native | — | yes | — | — |
| `temporal_control` | general | platform | planned | — | yes | — | — |
| `temporal_feature_extraction` | raster | raster | native | — | yes | — | — |
| `temporal_filtering` | platform | platform | planned | — | yes | — | — |
| `temporal_media_delivery` | temporal | platform | planned | — | no | — | — |
| `temporal_network_inspection` | network | network | native | — | yes | — | — |
| `temporal_profile` | general | statistics | native | — | yes | — | — |
| `temporal_route` | network | network | native | — | yes | — | — |
| `temporal_smoothing` | general | analysis | native | — | yes | — | — |
| `temporal_trend` | statistics | analysis | native | — | yes | — | — |
| `terrain_aspect` | raster | raster | native | — | yes | — | — |
| `terrain_contours` | raster | raster | native | — | yes | — | — |
| `terrain_derivatives` | raster | raster | native | — | yes | — | — |
| `terrain_geomorphometry` | raster | raster | native | — | yes | — | — |
| `terrain_hillshade` | raster | raster | native | — | yes | — | — |
| `terrain_hydrology` | raster | raster | native | — | yes | — | — |
| `terrain_hydrology_advanced` | raster | raster | native | — | yes | — | — |
| `terrain_measurement` | raster | raster | native | — | yes | — | — |
| `terrain_scene_binding` | cartography | presentation | planned | — | yes | — | — |
| `terrain_sky_view` | raster | raster | native | — | yes | — | — |
| `terrain_slope` | raster | raster | native | — | yes | — | — |
| `terrain_viewshed` | raster | raster | native | — | yes | — | — |
| `terrain_wetness_indices` | raster | raster | native | — | yes | — | — |
| `thematic_cartography` | platform | platform | planned | — | yes | — | — |
| `topology_workbench` | geometry | analysis | planned | — | no | — | — |
| `traffic_status` | network | network | native | — | no | — | — |
| `trajectory_apply` | general | platform | planned | — | yes | — | — |
| `trajectory_build` | general | analysis | native | — | yes | — | — |
| `trajectory_dwell` | general | analysis | native | — | yes | — | — |
| `trajectory_quality` | general | statistics | native | — | yes | — | — |
| `transit_routing` | network | network | native | — | no | — | — |
| `trend_surface` | general | analysis | native | — | yes | — | — |
| `triangulation_interpolation` | general | analysis | native | — | yes | — | — |
| `variogram_analysis` | general | analysis | native | — | yes | — | — |
| `vector_change_proposal` | geometry | analysis | planned | — | no | — | — |
| `vector_feature_editing` | geometry | analysis | planned | — | no | — | — |
| `volume_estimation` | raster | raster | native | — | yes | — | — |
| `voronoi_tessellation` | general | analysis | native | — | yes | — | — |
| `weights_sensitivity` | general | statistics | native | — | yes | — | — |
| `workspace_snapshot` | general | data_access | native | — | no | — | — |
| `workspace_state_inspection` | general | data_access | native | — | yes | — | — |
| `zonal_statistics` | raster | raster | native | — | yes | — | — |

## 结构审计发现（warning 级 · 治理清单）

| orphan_capability | cycle_detected | unreachable_tool | artifact_no_consumer | exposes_deprecated_tool |
| --- | --- | --- | --- | --- |
| 67 | 1 | 364 | 11 | 0 |

### orphan_capability（67）

- capability areal_interpolation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability band_statistics has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability bivariate_local_moran has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability bivariate_morans_i has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability block_kriging has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability change_detection has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability cloud_qc_advisory has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability cokriging has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability cost_distance_analysis has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability cross_k_function has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability cross_pair_correlation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability emerging_hotspot_analysis has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability endmember_extraction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability geographical_detector has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability geometry_dissolve has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability geostatistical_simulation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability gravity_accessibility has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability gwr has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability habitat_suitability has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability ica_transform has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability image_segmentation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability indicator_kriging has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability interpolation_model_selection has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability join_count_statistics has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability landscape_metrics has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability least_cost_path_analysis has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability local_gearys_c has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability local_join_count has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability mantel_test has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability mnf_transform has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability model_temporal_classification has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability nearest_neighbor_functions has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability network_centrality has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability pair_correlation_function has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability radiometric_normalization has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability raster_dimensionality_reduction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability raster_resample has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability rate_smoothing has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability regression_kriging has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability rx_anomaly_detection has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability sar_coherence has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability sar_terrain_geometry_correction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability sar_texture has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability space_time_interaction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability space_time_k_function has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatial_clustering has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatial_interaction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatial_regression has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatial_sampling has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatial_weights_diagnostics has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spatiotemporal_interpolation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spectral_target_detection has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability spectral_unmixing has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability tasseled_cap_transformation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability temporal_composite has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability temporal_feature_extraction has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability temporal_smoothing has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability terrain_geomorphometry has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability terrain_hydrology_advanced has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability terrain_measurement has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability terrain_sky_view has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability terrain_wetness_indices has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability trend_surface has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability triangulation_interpolation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability variogram_analysis has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability volume_estimation has no algorithm/tool provider and is not referenced by any workflow/template/fallback
- capability weights_sensitivity has no algorithm/tool provider and is not referenced by any workflow/template/fallback
### cycle_detected（1）

- capability:density_surface -> capability:grid_binning -> capability:density_surface (via capability)
### unreachable_tool（364）

- tool add_tile_service_layer is not exposed by any algorithm and has no capability/deprecation link
- tool analyze_vegetation_index is not exposed by any algorithm and has no capability/deprecation link
- tool bivariate_choropleth is not exposed by any algorithm and has no capability/deprecation link
- tool building_solar_shadow is not exposed by any algorithm and has no capability/deprecation link
- tool cancel_supply_plan is not exposed by any algorithm and has no capability/deprecation link
- tool capability_runtime_status is not exposed by any algorithm and has no capability/deprecation link
- tool catalog_conformance is not exposed by any algorithm and has no capability/deprecation link
- tool catalog_discover is not exposed by any algorithm and has no capability/deprecation link
- tool catalog_lookup is not exposed by any algorithm and has no capability/deprecation link
- tool check_batch_collection is not exposed by any algorithm and has no capability/deprecation link
- tool cluster_stability is not exposed by any algorithm and has no capability/deprecation link
- tool compare_task_coverage is not exposed by any algorithm and has no capability/deprecation link
- tool compile_workflow_semantics is not exposed by any algorithm and has no capability/deprecation link
- tool concave_hull is not exposed by any algorithm and has no capability/deprecation link
- tool delivery_capabilities is not exposed by any algorithm and has no capability/deprecation link
- tool density_edge_diagnostic is not exposed by any algorithm and has no capability/deprecation link
- tool detect_vegetation_change is not exposed by any algorithm and has no capability/deprecation link
- tool discover_task_data is not exposed by any algorithm and has no capability/deprecation link
- tool dorling_cartogram is not exposed by any algorithm and has no capability/deprecation link
- tool execute_python is not exposed by any algorithm and has no capability/deprecation link
- tool execute_supply_plan is not exposed by any algorithm and has no capability/deprecation link
- tool export_atlas is not exposed by any algorithm and has no capability/deprecation link
- tool fetch_external_table is not exposed by any algorithm and has no capability/deprecation link
- tool fetch_sentinel is not exposed by any algorithm and has no capability/deprecation link
- tool field_compute_apply is not exposed by any algorithm and has no capability/deprecation link
- tool field_compute_catalog is not exposed by any algorithm and has no capability/deprecation link
- tool field_compute_preview is not exposed by any algorithm and has no capability/deprecation link
- tool field_compute_result is not exposed by any algorithm and has no capability/deprecation link
- tool field_compute_status is not exposed by any algorithm and has no capability/deprecation link
- tool frame_product_bind is not exposed by any algorithm and has no capability/deprecation link
- tool frame_product_plan is not exposed by any algorithm and has no capability/deprecation link
- tool frame_product_status is not exposed by any algorithm and has no capability/deprecation link
- tool frame_product_unbind is not exposed by any algorithm and has no capability/deprecation link
- tool frame_product_update is not exposed by any algorithm and has no capability/deprecation link
- tool geoai_prompt_artifact_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool geoai_semantic_zero_shot is not exposed by any algorithm and has no capability/deprecation link
- tool geodesy_overlay is not exposed by any algorithm and has no capability/deprecation link
- tool get_child_districts is not exposed by any algorithm and has no capability/deprecation link
- tool get_data_delivery is not exposed by any algorithm and has no capability/deprecation link
- tool get_district is not exposed by any algorithm and has no capability/deprecation link
- tool get_generated_file is not exposed by any algorithm and has no capability/deprecation link
- tool get_impact is not exposed by any algorithm and has no capability/deprecation link
- tool get_local_child_districts is not exposed by any algorithm and has no capability/deprecation link
- tool get_sub_districts_polygons is not exposed by any algorithm and has no capability/deprecation link
- tool get_supply_plan_status is not exposed by any algorithm and has no capability/deprecation link
- tool get_township_center is not exposed by any algorithm and has no capability/deprecation link
- tool get_upload_info is not exposed by any algorithm and has no capability/deprecation link
- tool gis_component_query is not exposed by any algorithm and has no capability/deprecation link
- tool gis_method_explain is not exposed by any algorithm and has no capability/deprecation link
- tool gis_method_qualify is not exposed by any algorithm and has no capability/deprecation link
- tool gis_method_rank is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_detail is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_job_prepare is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_job_start is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_job_status is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_policy is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_replay_check is not exposed by any algorithm and has no capability/deprecation link
- tool gis_skill_search is not exposed by any algorithm and has no capability/deprecation link
- tool gis_task_classify is not exposed by any algorithm and has no capability/deprecation link
- tool gis_template_plan is not exposed by any algorithm and has no capability/deprecation link
- tool idw_contours is not exposed by any algorithm and has no capability/deprecation link
- tool import_batch_commit is not exposed by any algorithm and has no capability/deprecation link
- tool import_batch_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool import_batch_preview is not exposed by any algorithm and has no capability/deprecation link
- tool import_batch_receipt is not exposed by any algorithm and has no capability/deprecation link
- tool import_commit_status is not exposed by any algorithm and has no capability/deprecation link
- tool import_plan_configure is not exposed by any algorithm and has no capability/deprecation link
- tool input_tips is not exposed by any algorithm and has no capability/deprecation link
- tool inspect_data_service is not exposed by any algorithm and has no capability/deprecation link
- tool inspect_edit_constraints is not exposed by any algorithm and has no capability/deprecation link
- tool interpolation_block_cv is not exposed by any algorithm and has no capability/deprecation link
- tool inventory_layers is not exposed by any algorithm and has no capability/deprecation link
- tool list_generated_files is not exposed by any algorithm and has no capability/deprecation link
- tool list_uploaded_data is not exposed by any algorithm and has no capability/deprecation link
- tool lorenz_gini is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_cancel_inference is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_check_compatibility is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_compare_results is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_estimate_resources is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_evaluate_model is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_inspect_model is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_inspect_provenance is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_list_models is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_model_history is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_publish_layers is not exposed by any algorithm and has no capability/deprecation link
- tool modelops_record_metrics is not exposed by any algorithm and has no capability/deprecation link
- tool nearest_distance_to_lines is not exposed by any algorithm and has no capability/deprecation link
- tool nearest_facility is not exposed by any algorithm and has no capability/deprecation link
- tool osrm_trip is not exposed by any algorithm and has no capability/deprecation link
- tool plan_map_scene is not exposed by any algorithm and has no capability/deprecation link
- tool plan_task_supply is not exposed by any algorithm and has no capability/deprecation link
- tool preview_data_delivery is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_export is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_export_plan is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_import is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_import_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_import_plan is not exposed by any algorithm and has no capability/deprecation link
- tool project_exchange_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool publication_draft is not exposed by any algorithm and has no capability/deprecation link
- tool publication_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool publication_prepare is not exposed by any algorithm and has no capability/deprecation link
- tool publication_validate is not exposed by any algorithm and has no capability/deprecation link
- tool python_workspace is not exposed by any algorithm and has no capability/deprecation link
- tool query_dataset is not exposed by any algorithm and has no capability/deprecation link
- tool query_federated_data is not exposed by any algorithm and has no capability/deprecation link
- tool query_osm_boundary is not exposed by any algorithm and has no capability/deprecation link
- tool refresh_data_source is not exposed by any algorithm and has no capability/deprecation link
- tool resolve_field_semantics is not exposed by any algorithm and has no capability/deprecation link
- tool return_supply_to_analysis is not exposed by any algorithm and has no capability/deprecation link
- tool revalidate is not exposed by any algorithm and has no capability/deprecation link
- tool run_spatial_simulation is not exposed by any algorithm and has no capability/deprecation link
- tool scenario_compare is not exposed by any algorithm and has no capability/deprecation link
- tool search_and_extract_poi is not exposed by any algorithm and has no capability/deprecation link
- tool search_spatial_catalog is not exposed by any algorithm and has no capability/deprecation link
- tool set_map_scene is not exposed by any algorithm and has no capability/deprecation link
- tool set_scene_assets is not exposed by any algorithm and has no capability/deprecation link
- tool stac_imagery_search is not exposed by any algorithm and has no capability/deprecation link
- tool storymap_author is not exposed by any algorithm and has no capability/deprecation link
- tool submit_data_delivery is not exposed by any algorithm and has no capability/deprecation link
- tool suitability_grid is not exposed by any algorithm and has no capability/deprecation link
- tool survey_create_design is not exposed by any algorithm and has no capability/deprecation link
- tool survey_get_estimate is not exposed by any algorithm and has no capability/deprecation link
- tool survey_progress is not exposed by any algorithm and has no capability/deprecation link
- tool survey_record_reference is not exposed by any algorithm and has no capability/deprecation link
- tool survey_samples is not exposed by any algorithm and has no capability/deprecation link
- tool temporal_view_bind is not exposed by any algorithm and has no capability/deprecation link
- tool temporal_view_compare is not exposed by any algorithm and has no capability/deprecation link
- tool temporal_view_control is not exposed by any algorithm and has no capability/deprecation link
- tool temporal_view_status is not exposed by any algorithm and has no capability/deprecation link
- tool temporal_view_unbind is not exposed by any algorithm and has no capability/deprecation link
- tool topology_check_run is not exposed by any algorithm and has no capability/deprecation link
- tool topology_check_status is not exposed by any algorithm and has no capability/deprecation link
- tool topology_finding_detail is not exposed by any algorithm and has no capability/deprecation link
- tool topology_findings_list is not exposed by any algorithm and has no capability/deprecation link
- tool topology_repair_preview is not exposed by any algorithm and has no capability/deprecation link
- tool topology_ruleset_configure is not exposed by any algorithm and has no capability/deprecation link
- tool trajectory_apply is not exposed by any algorithm and has no capability/deprecation link
- tool trajectory_query is not exposed by any algorithm and has no capability/deprecation link
- tool update_layer_appearance is not exposed by any algorithm and has no capability/deprecation link
- tool valhalla_isochrone is not exposed by any algorithm and has no capability/deprecation link
- tool validate_execution_plan is not exposed by any algorithm and has no capability/deprecation link
- tool vector_change_proposal_create is not exposed by any algorithm and has no capability/deprecation link
- tool vector_change_proposal_diff is not exposed by any algorithm and has no capability/deprecation link
- tool vector_change_proposal_list is not exposed by any algorithm and has no capability/deprecation link
- tool vector_change_proposal_rebase_preview is not exposed by any algorithm and has no capability/deprecation link
- tool vector_dataset_provision is not exposed by any algorithm and has no capability/deprecation link
- tool vector_feature_edit_commit is not exposed by any algorithm and has no capability/deprecation link
- tool vector_feature_edit_history is not exposed by any algorithm and has no capability/deprecation link
- tool vector_feature_edit_preview is not exposed by any algorithm and has no capability/deprecation link
- tool vector_feature_lineage is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_action_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_adopt_project_data_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_analysis_workflow_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_analysis_workflow_recompute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_analysis_workflow_run is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_analysis_workflow_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_apply_composition is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_apply_paper_scale_generalization is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_apply_scale_portrayal is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_results is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_retry_child is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_batch_submit is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_bivariate_reliability_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_bivariate_reliability_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_bivariate_reliability_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_check_project_source_updates is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_checkpoint is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_comparison_close is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_comparison_configure is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_comparison_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_comparison_open is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_compile_map_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_component_catalog is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_continuation_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_crs_lookup is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_describe_source is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_list_operations is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_lock is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_plan_upsert is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_result is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_coordop_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_cube_window_compare is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_cube_window_describe is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_cube_window_freeze is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_cube_window_open is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_cube_window_series is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_commit is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_decide is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_describe_sources is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_execute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_plan_upsert is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_result is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_review_queue is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_fusion_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_describe is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_list is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_plan_upsert is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_result is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_data_join_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_design_spec_create is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_design_spec_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_design_spec_list is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_design_spec_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_design_spec_version is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_diagram_symbol_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_diagram_symbol_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_diagram_symbol_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_discard_project_data_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_discover_components is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_export is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_run is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_dorling_cartogram_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_execute_project_data_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_explain_stale_map_product is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_drill is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_export is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_plan_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_view_save is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_view_update is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_exploration_views is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_field_contract_assess is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_field_contract_draft is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_field_contract_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_field_contract_result is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_execute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_report is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_georef_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_goal_repair_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_goal_repair_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_goal_repair_start is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_goal_repair_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_inspect_paper_scale_generalization is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_inspect_scale_portrayal is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_label_author is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_label_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_layer_remove is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_layer_upsert is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_layout_set is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_list_composition_template_assets is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_acceptance_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_combine is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_design_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_design_check_bindings is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_design_extract is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_design_recommend is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_design_select is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_export is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_intent is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_operation is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_product is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_remediation_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_remediation_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_add_member is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_consistency is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_create is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_list is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_propagation_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_map_series_propagation_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_adopt is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_compare is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_prediction_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_prediction_compare is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_prediction_execute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_prediction_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_prediction_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_run is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_method_experiment_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_capabilities is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_create_draft is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_create_draft_from_trace is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_deprecate is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_find_reusable is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_instantiate_run is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_list_models is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_patch is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_preview_trace is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_publish is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_validate is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_builder_validate_execution is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_model_catalog is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_pick_detail is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_plan_component_replace is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_preview_paper_scale_generalization is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_preview_project_data_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_capabilities is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_export is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_pages is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_print_layout_propose is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_product_edit is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_project_refresh_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_expression_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_expression_describe is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_expression_export is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_expression_probe is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_sampling_execute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_sampling_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_sampling_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_sampling_results is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_raster_sampling_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_requirement_compile is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_rollback is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_rollback_project_data_refresh is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_save_composition_template is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_abandon is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_adopt is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_compare is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_execute is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_lock is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_propose is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_scenario_revert is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_selection_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_selection_scope is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_series_production_submit is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_session_budget_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_session_model_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_state_get is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_asset_create is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_asset_list is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_layer_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_layer_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_layer_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_symbol_layer_unbind is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_cancel is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_capabilities is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_plan is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_result is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_status is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_temporal_media_submit is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_thematic_style_apply is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_thematic_style_inspect is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_thematic_style_preview is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_turn_context_receipt is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_user_decision is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_view_anchor is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_view_restore is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_view_scope is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_visual_evidence_read is not exposed by any algorithm and has no capability/deprecation link
- tool webgis_world_state is not exposed by any algorithm and has no capability/deprecation link
- tool worldbank_choropleth is not exposed by any algorithm and has no capability/deprecation link
### artifact_no_consumer（11）

- artifact type artifact is produced but never accepted/bound/consumed by any node
- artifact type change_set is produced but never accepted/bound/consumed by any node
- artifact type event_table is produced but never accepted/bound/consumed by any node
- artifact type hotspot_result is produced but never accepted/bound/consumed by any node
- artifact type job is produced but never accepted/bound/consumed by any node
- artifact type manifest is produced but never accepted/bound/consumed by any node
- artifact type od_matrix is produced but never accepted/bound/consumed by any node
- artifact type plan_ref is produced but never accepted/bound/consumed by any node
- artifact type proximity_zone is produced but never accepted/bound/consumed by any node
- artifact type service_area is produced but never accepted/bound/consumed by any node
- artifact type sqv is produced but never accepted/bound/consumed by any node
### 其他 warning（26）

- **dangling_endpoint**: tool:conditional_quantile_zonal_stats -produces-> artifact_type:artifact: endpoint artifact_type:artifact not a node
- **dangling_endpoint**: tool:execute_python -consumes-> artifact_type:data: endpoint artifact_type:data not a node
- **dangling_endpoint**: tool:execute_python -consumes-> artifact_type:upload: endpoint artifact_type:upload not a node
- **dangling_endpoint**: tool:execute_python -produces-> artifact_type:artifact: endpoint artifact_type:artifact not a node
- **dangling_endpoint**: tool:execute_python -produces-> artifact_type:data: endpoint artifact_type:data not a node
- **dangling_endpoint**: tool:field_compute_apply -produces-> artifact_type:data: endpoint artifact_type:data not a node
- **dangling_endpoint**: tool:import_batch_commit -produces-> artifact_type:data: endpoint artifact_type:data not a node
- **dangling_endpoint**: tool:materialize_dataset -produces-> artifact_type:data: endpoint artifact_type:data not a node

